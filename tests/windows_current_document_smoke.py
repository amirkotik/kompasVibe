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


def main():
    import pythoncom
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
            d.close_current()
            d.assembly_new('asm','Keep this assembly')
            d.assembly_add_part('one',file=str(component),fixed=True)
            original_doc=editor._document_key(d._doc);document_count=app.Documents.Count
            editor=NativeModelEditor(d);server._model_editor=editor
            view=editor.inspect();target=view['targets'][0]['target_id']
            script=f"a=Assembly.current({target!r})\na.add({str(component)!r},x=30)\na.expect(bbox=(50,10,5),parts=2)"
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND ASSEMBLY',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='ok',result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count
            view=editor.inspect();target=view['targets'][0]['target_id']
            script=f"a=Assembly.current({target!r})\na.add({str(component)!r},x=80)\na.expect(bbox=(999,10,5),parts=3)"
            result=json.loads(server.tool_kompas_run_script(script))
            print('APPEND ASSEMBLY ROLLBACK',json.dumps(result,ensure_ascii=False),flush=True)
            assert result['status']=='rolled_back',result
            assert result['measurements']['parts']==2,result
            assert editor._document_key(d._doc)==original_doc and app.Documents.Count==document_count
            print('PASS: Part.current and Assembly.current preserve document identity; rejected additions removed',flush=True)
        finally:
            d.close_current()
            if previous is not None:previous.Active=True


if __name__=='__main__':main()
