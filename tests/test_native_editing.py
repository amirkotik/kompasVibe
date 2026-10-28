import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from kompas_mcp.builder import compile_script_to_plans
from kompas_mcp.driver import DriverError, KompasDriver
from kompas_mcp.executor import execute
from kompas_mcp.native_editing import Binding, NativeModelEditor
from kompas_mcp.schemas import BBox, Measurements
from kompas_mcp import server


class Harness(NativeModelEditor):
    """Replace COM access, retaining discovery revision checks and transactions."""
    def __init__(self, driver, state):
        super().__init__(driver)
        self.state = state

    def _scan(self):
        return [({"tree_path":"1", "name":"base", "type":25, "valid":True, "error":0,
                  "excluded":False, "update_stamp":1, "depth":self.state.depth}, self.state)]

    def _collect(self, rows):
        def set_value(prop, value):
            setattr(self.state, prop, value)
            if prop == "width" and value > 300:
                raise DriverError("Width rejected after partial mutation")
        bindings = {p:Binding(lambda prop=p:getattr(self.state,prop), lambda v,prop=p:set_value(prop,v)) for p in ('depth','width')}
        record = {"key":"feature/1", "kind":"feature", "name":"base", "reference":1,
                  "parameters":{p:{"value":b.get()} for p,b in bindings.items()}}
        return [{"record":record,"raw":self.state,"bindings":bindings}], {}

    def prepare(self):
        items, self._references = self._collect(self._scan())
        self._targets = {"target":items[0]}
        self._bound_doc = self.driver._doc
        self._document = self._document_key(self.driver._doc)
        self._general_revision = self._signature(self._scan(),items)


class NativeEditingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = SimpleNamespace(depth=12.0,width=100.0,Update=lambda:True)
        self.driver = KompasDriver(Path(self.tmp.name))
        self.driver._part = SimpleNamespace(RebuildModel=lambda _:True)
        self.driver._doc = SimpleNamespace(PathName='part.m3d',Name='part',DocumentType=4,ReadOnly=False)
        self.driver.connect = lambda:SimpleNamespace(ActiveDocument=self.driver._doc)
        self.driver.measure = lambda:Measurements(bbox=BBox(min=(0,0,0),max=(self.state.width,60,self.state.depth)),
                                                  volume_mm3=self.state.width*60*self.state.depth,bodies=1,broken_operations=())
        self.editor = Harness(self.driver,self.state)
        self.editor.prepare()

    def edit(self, params, bbox=(120,60,18)):
        return self.editor.edit_model(changes=[{'target_id':'target','parameters':params}],expected_bbox=bbox)

    def test_multiple_properties_change_same_existing_object(self):
        result=self.edit({'depth':18,'width':120})
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['changed_parameters'],2)
        self.assertFalse(result['saved'])
        self.assertEqual(self.driver._doc.PathName,'part.m3d')

    def test_partial_setter_failure_restores_all_original_values(self):
        result=self.edit({'depth':18,'width':400},bbox=(400,60,18))
        self.assertEqual(result['status'],'rolled_back')
        self.assertEqual((self.state.depth,self.state.width),(12,100))

    def test_failed_acceptance_restores_all_parameters(self):
        result=self.edit({'depth':18,'width':120},bbox=(999,60,18))
        self.assertEqual(result['status'],'rolled_back')
        self.assertEqual((self.state.depth,self.state.width),(12,100))

    def test_unknown_property_and_reference_do_not_mutate(self):
        for params in ({'unknown':3},{'depth':{'reference':999}}):
            with self.subTest(params=params),self.assertRaises(DriverError):self.edit(params)
        self.assertEqual(self.state.depth,12)

    def test_nested_nonfinite_number_is_rejected_before_mutation(self):
        for value in (math.nan,math.inf,-math.inf):
            with self.subTest(value=value),self.assertRaises(DriverError):self.edit({'depth':value})
        self.assertEqual(self.state.depth,12)

    def test_stale_snapshot_requires_discovery_again(self):
        self.state.width=101
        with self.assertRaisesRegex(DriverError,'изменилась'):self.edit({'depth':18})
        self.assertEqual(self.state.depth,12)

    def test_client_cannot_use_old_targets_after_edit(self):
        self.assertEqual(self.edit({'depth':18,'width':120})['status'],'ok')
        with self.assertRaises(DriverError):self.edit({'depth':20})

    def test_invalid_component_matrix_rejected_before_touching_component(self):
        identity=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]
        for index,value in ((3,1.),(5,2.)):
            matrix=identity.copy();matrix[index]=value
            with self.subTest(index=index),self.assertRaises(DriverError):
                self.editor._set_matrix(object(),matrix)


class EditingRPCStatusTests(unittest.TestCase):
    def test_failed_current_document_edits_are_mcp_errors(self):
        for tool in ('kompas_run_script','kompas_edit_model'):
            for status in ('ok','rolled_back','rollback_failed'):
                with self.subTest(tool=tool,status=status),patch.object(server,'dispatch_tool',return_value=json.dumps({'status':status})):
                    result=server.handle_rpc_request({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':tool,'arguments':{}}})
                    self.assertEqual(result['result']['isError'],status!='ok')


class CurrentDocumentDSLTests(unittest.TestCase):
    def test_rollback_deletes_added_component_not_its_source_features(self):
        added=[({'tree_path':path},path) for path in ('3','3.1','3.1.1','3.2','4','4.1')]
        self.assertEqual([raw for _,raw in NativeModelEditor._added_roots(added)],['3','4'])

    def test_part_current_never_inserts_new_or_autosave(self):
        plan=compile_script_to_plans("p=Part.current('target')\ns=p.sketch('XY')\np.circle(s,10)\np.extrude(s,2,mode='join')\np.expect(bbox=(20,20,12),bodies=1)")[0]
        self.assertEqual(plan.edit_target,'target')
        self.assertEqual(plan.ops[0].op,'document.rebuild')
        self.assertFalse(any(op.op in ('document.new','assembly.new','document.save') for op in plan.ops))
        with self.assertRaisesRegex(ValueError,'checked editor'):execute(plan,None)

    def test_current_plan_refuses_explicit_save(self):
        with self.assertRaises(ValidationError):
            compile_script_to_plans("p=Part.current('target')\np.save('overwrite.m3d')")

    def test_assembly_current_preserves_document(self):
        plan=compile_script_to_plans("a=Assembly.current('target')\na.add('part.m3d',x=10)\na.expect(bbox=(40,10,5),parts=2)")[0]
        self.assertEqual([op.op for op in plan.ops],['document.rebuild','assembly.add_part'])
        self.assertEqual(plan.edit_target,'target')

    def test_normal_generation_keeps_original_behaviour(self):
        plan=compile_script_to_plans("p=Part('New')\ns=p.sketch()\np.circle(s,10)\np.extrude(s,2)")[0]
        self.assertFalse(plan.edit_target)
        self.assertEqual(plan.ops[0].op,'document.new')
        self.assertEqual(plan.ops[-1].op,'document.save')


if __name__=='__main__':unittest.main()
