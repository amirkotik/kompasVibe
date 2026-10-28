"""Real KOMPAS regression for native properties, sketches and assemblies.

Uses only temporary test documents and never starts or restarts an MCP server.
"""
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kompas_mcp.driver import CastTo, KompasDriver
from kompas_mcp.native_editing import NativeModelEditor
from kompas_mcp.schemas import EdgeSelector


def main():
    import pythoncom
    from win32com import client
    pythoncom.CoInitialize()
    app = CastTo(client.GetActiveObject("KOMPAS.Application.7"), "IApplication")
    previous = app.ActiveDocument
    with tempfile.TemporaryDirectory(prefix="kompas-native-smoke-", ignore_cleanup_errors=True) as temp:
        d = KompasDriver(temp)
        d._app = app
        try:
            d.document_new("doc", "Native editing test")
            d.sketch_create("s", plane="XY")
            d.sketch_rectangle("rect", sketch="s", width=100, height=60)
            d.feature_extrude("base", sketch="s", depth=12, mode="new")
            d.feature_hole("hole", diameter=10, on_face_of="base")
            d.feature_fillet("round", edges=EdgeSelector(of="base", where="top"), radius=1)
            d._part.AddVariable("test_length", 20, "MCP test")
            editor = NativeModelEditor(d)
            view = editor.inspect(include_geometry=True)
            print("TARGETS", json.dumps([{k:t[k] for k in ('target_id','kind','name','parameters')} for t in view['targets']],ensure_ascii=False), flush=True)
            circle = next(t for t in view['targets'] if 'ICircle.Radius' in t['parameters'])
            result = editor.edit_model(changes=[{'target_id':circle['target_id'],'parameters':{'ICircle.Radius':7}}],expected_bbox=(100,60,12))
            print("CIRCLE",json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect(include_geometry=True)
            changes=[]
            for t in view['targets']:
                p=t['parameters']
                if 'ILineSegment.X1' not in p:continue
                update={}
                for key in ['ILineSegment.X1','ILineSegment.X2']:
                    old=p[key]['value']
                    if abs(abs(old)-50)<1e-6:update[key]=60 if old>0 else -60
                if update:changes.append({'target_id':t['target_id'],'parameters':update})
            circle=next(t for t in view['targets'] if 'ICircle.Radius' in t['parameters'])
            changes.append({'target_id':circle['target_id'],'parameters':{'ICircle.Radius':8}})
            result=editor.edit_model(changes=changes,expected_bbox=(120,60,12))
            print("SKETCH BATCH",json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect()
            fillet=next(t for t in view['targets'] if 'IFillet.Radius1' in t['parameters'])
            result=editor.edit_model(changes=[{'target_id':fillet['target_id'],'parameters':{'IFillet.Radius1':2}}],expected_bbox=(120,60,12))
            print("FILLET",json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect()
            variable=next(t for t in view['targets'] if t['kind']=='variable' and t['name']=='test_length')
            result=editor.edit_model(changes=[{'target_id':variable['target_id'],'parameters':{'IVariable7.Value':25}}],expected_bbox=(120,60,12))
            print("VARIABLE",json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect()
            variable=next(t for t in view['targets'] if t['kind']=='variable' and t['name']=='test_length')
            result=editor.edit_model(changes=[{'target_id':variable['target_id'],'parameters':{'IVariable7.Expression':'30'}}],expected_bbox=(120,60,12))
            print('EXPRESSION',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect(include_topology=True)
            fillet=next(t for t in view['targets'] if 'IFillet.Radius1' in t['parameters'])
            edge=next(t for t in view['targets'] if t['kind']=='topology' and t['key'].startswith('feature/3/topology/7/')
                      and t.get('endpoints') and all(abs(p[2])<1e-6 for p in t['endpoints'])
                      and sum((t['endpoints'][0][i]-t['endpoints'][1][i])**2 for i in range(3))>1)
            result=editor.edit_model(changes=[{'target_id':fillet['target_id'],'parameters':{'IFillet.BaseObjects':[{'target_id':edge['target_id']}]}}],expected_bbox=(120,60,12))
            print('TOPOLOGY REFERENCE',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result

            view=editor.inspect()
            fillet=next(t for t in view['targets'] if 'IFillet.Radius1' in t['parameters'])
            result=editor.edit_model(changes=[{'target_id':fillet['target_id'],'parameters':{'IFillet.Radius1':3}}],expected_bbox=(999,60,12))
            print("NATIVE ROLLBACK",json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='rolled_back',result
            d.close_current()

            # Other operation families use the same discovered-property path.
            d.document_new('ops', 'Operation editing test')
            d.sketch_create('s', plane='XY')
            d.sketch_rectangle('rect', sketch='s', width=100, height=60)
            d.feature_extrude('base', sketch='s', depth=12, mode='new')
            d.feature_chamfer('chamfer', edges=EdgeSelector(of='base', where='top'), distance=1)
            editor=NativeModelEditor(d)
            view=editor.inspect()
            base=next(t for t in view['targets'] if 'IExtrusion.Depth.normal' in t['parameters'])
            chamfer=next(t for t in view['targets'] if 'IChamfer.Distance1' in t['parameters'])
            result=editor.edit_model(changes=[
                {'target_id':base['target_id'],'parameters':{'IExtrusion.Depth.normal':18}},
                {'target_id':chamfer['target_id'],'parameters':{'IChamfer.Distance1':2}},
            ],expected_bbox=(100,60,18))
            print('EXTRUSION AND CHAMFER',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            view=editor.inspect()
            chamfer=next(t for t in view['targets'] if 'IChamfer.Distance1' in t['parameters'])
            result=editor.edit_model(changes=[{'target_id':chamfer['target_id'],'parameters':{'IFeature7.Excluded':True}}],
                                     expected_bbox=(100,60,18),expected_volume=100*60*18)
            print('EXCLUDE',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            d.feature_hole('hole',diameter=6,plane='XY',offset=18,center=(-30,0))
            d.feature_pattern_linear('pattern',of='hole',count=2,step=20)
            view=editor.inspect()
            pattern=next(t for t in view['targets'] if 'ILinearPattern.Count1' in t['parameters'])
            result=editor.edit_model(changes=[{'target_id':pattern['target_id'],'parameters':{'ILinearPattern.Count1':3,'ILinearPattern.Step1':25}}],
                                     expected_bbox=(100,60,18),expected_volume=100*60*18-3*math.pi*9*18)
            print('PATTERN',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            d.close_current()

            d.document_new('rotation','Revolution editing test')
            d.sketch_create('profile',plane='XZ')
            d.sketch_rectangle('rect',sketch='profile',width=10,height=10,center=(15,5))
            d.feature_revolve('revolve',sketch='profile',axis='Z')
            editor=NativeModelEditor(d)
            view=editor.inspect()
            revolve=next(t for t in view['targets'] if 'IRotated.Angle.normal' in t['parameters'])
            result=editor.edit_model(changes=[{'target_id':revolve['target_id'],'parameters':{'IRotated.Angle.normal':180}}],
                                     expected_bbox=(40,20,10),expected_volume=math.pi*(20**2-10**2)*10/2)
            print('REVOLUTION',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            d.close_current()

            # A separate small part provides a simple, exact assembly test.
            d.document_new("doc2", "Component test")
            d.sketch_create("s2",plane="XY")
            d.sketch_rectangle("rect2",sketch="s2",width=20,height=10)
            d.feature_extrude("block",sketch="s2",depth=5,mode="new")
            part=Path(temp)/'component.m3d'
            d._doc.SaveAs(str(part))
            d.close_current()
            d.assembly_new('asm','Existing assembly test')
            d.assembly_add_part('a',file=str(part),fixed=True)
            d.assembly_add_part('b',file=str(part),x=40)
            assembly=Path(temp)/'assembly.a3d'
            d._doc.SaveAs(str(assembly))
            d.close_current()
            d=KompasDriver(temp);d._app=app
            editor=NativeModelEditor(d)
            view=editor.inspect(str(assembly))
            print('ASSEMBLY TARGETS',json.dumps(view,ensure_ascii=False),flush=True)
            component=next(t for t in view['targets'] if t['kind']=='component' and abs(t['parameters']['placement.position']['value'][0]-40)<1e-6)
            result=editor.edit_model(changes=[{'target_id':component['target_id'],'parameters':{'placement.position':[30,0,0],'placement.rotation':[0,0,90]}}],expected_bbox=(45,20,5),expected_parts=2)
            print('ASSEMBLY MOVE',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            view=editor.inspect()
            component=next(t for t in view['targets'] if t['kind']=='component' and abs(t['parameters']['placement.position']['value'][0]-30)<1e-6)
            result=editor.edit_model(changes=[{'target_id':component['target_id'],'parameters':{'placement.position':[80,0,0]}}],expected_bbox=(999,20,5),expected_parts=2)
            print('ASSEMBLY ROLLBACK',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='rolled_back',result
            print('PASS: sketch geometry, batch edits, fillet, chamfer, extrusion, exclusion, pattern, revolution, variables, references, rollback, existing assembly move/rotate/rollback',flush=True)
        finally:
            d.close_current()
            if previous is not None:previous.Active=True


if __name__=='__main__':main()
