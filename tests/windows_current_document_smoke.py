"""Checked additions to existing documents. No MCP server process is started."""
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from kompas_mcp.driver import CastTo,KompasDriver
from kompas_mcp.native_editing import NativeModelEditor
from kompas_mcp import server
from kompas_mcp.com_support import configure_cache


def main():
    import pythoncom
    configure_cache()
    from win32com import client
    pythoncom.CoInitialize()
    app=CastTo(client.GetActiveObject('KOMPAS.Application.7'),'IApplication')
    previous=app.ActiveDocument
    with tempfile.TemporaryDirectory(prefix='kompas-current-smoke-',ignore_cleanup_errors=True) as temp:
        d=KompasDriver(temp);d._app=app
        try:
            d.document_new('doc','Keep this document')
            d.sketch_create('s',plane='XY')
            d.sketch_rectangle('rect',sketch='s',width=20,height=10)
            d.feature_extrude('base',sketch='s',depth=5,mode='new')
            component=Path(temp)/'component.m3d'
            d._doc.SaveAs(str(component))
            editor=NativeModelEditor(d)
            original_doc=editor._document_key(d._doc)
            document_count=app.Documents.Count
            view=editor.inspect()
            target=view['targets'][0]['target_id']
            script=f"p=Part.current({target!r})\ns=p.sketch('XY',offset=5)\np.circle(s,6)\np.extrude(s,4,mode='join')\np.expect(bbox=(20,10,9),volume={1000+math.pi*9*4},bodies=1)"
            server._driver=d;server._model_editor=editor
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND PART',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count
            view=editor.inspect();target=view['targets'][0]['target_id']
            script=f"p=Part.current({target!r})\ns=p.sketch('XY',offset=9)\np.circle(s,4)\np.extrude(s,3,mode='join')\np.expect(bbox=(999,10,12),bodies=1)"
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND ROLLBACK',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='rolled_back',result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count

            color = CastTo(d._part, "IColorParam7")
            original_color = (color.Color, color.UseColor)
            target = editor.inspect()["targets"][0]
            rgb = 46 | (95 << 8) | (211 << 16)
            changes = [{"target_id": target["target_id"], "parameters": {
                "IColorParam7.Color": rgb,
            }}]
            result = json.loads(server.tool_kompas_edit_model(changes=changes, expected_bbox=[20, 10, 9]))
            assert result["status"] == "error" and "allow_color_change" in result["error"] and (color.Color, color.UseColor) == original_color, result
            changes[0]["target_id"] = editor.inspect()["targets"][0]["target_id"]
            result = editor.edit_model(changes=changes, allow_color_change=True, expected_bbox=[999, 10, 9])
            assert result["status"] == "rolled_back" and (color.Color, color.UseColor) == original_color, result
            changes[0]["target_id"] = editor.inspect()["targets"][0]["target_id"]
            result = editor.edit_model(changes=changes, allow_color_change=True, expected_bbox=[20, 10, 9])
            assert result["status"] == "ok" and color.Color == rgb, result
            print("PASS: explicit 3D part color, opt-in and rollback", flush=True)

            d.close_current()
            d.assembly_new('asm','Keep this assembly')
            d.assembly_add_part('one',file=str(component),fixed=True)
            original_doc=editor._document_key(d._doc);document_count=app.Documents.Count
            editor=NativeModelEditor(d);server._model_editor=editor
            view=editor.inspect();target=view['targets'][0]['target_id']
            base=next(t["target_id"] for t in view["targets"] if t["kind"] == "component")
            script=f"a=Assembly.current({target!r})\nc=a.add({str(component)!r},x=30)\na.mate_dependent({base!r}, c)\na.expect(bbox=(50,10,5),parts=2)"
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND ASSEMBLY',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count
            assert d._part.MateConstraints.Count == 1
            view=editor.inspect();target=view['targets'][0]['target_id']
            parts=[t for t in view["targets"] if t["kind"] == "component"]
            assert len(parts) == 2 and all(t["position_defined"] for t in parts)
            base=parts[0]["target_id"]
            script=f"a=Assembly.current({target!r})\nc=a.add({str(component)!r},x=80)\na.mate_dependent({base!r}, c)\na.expect(bbox=(999,10,5),parts=3)"
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND ASSEMBLY ROLLBACK',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='rolled_back',result
            assert result['measurements']['parts']==2,result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count
            assert d._part.MateConstraints.Count == 1
            view = editor.inspect()
            cover = [t for t in view["targets"] if t["kind"] == "component"][1]
            changes = [{"target_id": cover["target_id"], "parameters": {
                "IColorParam7.UseColor": 0, "IColorParam7.Color": rgb,
            }}]
            result = editor.edit_model(changes=changes, allow_color_change=True, expected_bbox=[50, 10, 5])
            assert result["status"] == "ok", result
            assert d._part.MateConstraints.Count == 1
            print("PASS: change component instance color in existing assembly", flush=True)
            print('PASS: Part.current and Assembly.current preserve document identity; rejected additions removed',flush=True)
            d.close_current()
            script = f"""p=Part("New base")
s=p.sketch("XY")
p.rect(s,20,10)
p.extrude(s,5)
p.save("new_base.m3d")
p.expect(bbox=(20,10,5),bodies=1)
a=Assembly("New test assembly")
base=a.add(p,fixed=True)
cover=a.add({str(component)!r},x=30)
a.mate_dependent(base,cover)
a.expect(bbox=(50,10,5),parts=2)
"""
            report = server.tool_kompas_run_script(script)
            assert report.count("Приёмка: принято") == 2, report
            assert d._part.MateConstraints.Count == 1
            print("PASS: new part and mated assembly in a single DSL call", flush=True)
        finally:
            d.close_current()
            for index in reversed(range(int(app.Documents.Count))):
                doc = app.Documents.Item(index)
                if doc.PathName and Path(doc.PathName).parent == Path(temp):
                    doc.Close(0)
            if previous is not None:previous.Active=True


if __name__=='__main__':main()
