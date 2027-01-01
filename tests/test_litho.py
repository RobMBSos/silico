import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import build, explorer, lab, litho, studio

COMMAND = litho.command
# Stands in for LithoView: it writes its own arguments as the picture and reports as the program does.
FAKE = """import json, sys
args = sys.argv[1:]
if args[0] == "info":
    print(json.dumps({"bbox_um": [0, 0, 10, 20]}))
    raise SystemExit
if "broken" in open(args[1], "rb").read().decode():
    print("no top cell", file=sys.stderr)
    raise SystemExit(2)
open(args[args.index("-o") + 1], "w").write(" ".join(args))
print(json.dumps({"layers": ["Metal 1"], "from_um": [0, 5], "to_um": [10, 5], "vertical_exaggeration": 3.21, "ms": 1}))
"""


# The page in Node, with the few parts of a browser that the pictures touch. Each test answers the requests by hand.
PAGE = r"""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs')
class Node{
  constructor(tag,text='',cls=''){this.tag=tag;this.textContent=text;this.className=cls;this.children=[]}
  append(...x){this.children.push(...x)}
  add(x){this.append(x)}
  replaceChildren(...x){this.children=x}
  all(){return [this,...this.children.flatMap(c=>c instanceof Node?c.all():[])]}
  text(){return this.all().map(n=>n.textContent).join('|')}
}
const el=(...a)=>new Node(...a),notice=el('p'),saved=[],revoked=[]
let urls=0
const page=vm.createContext({
  el,Option:Node,Blob,atob,state:{litho:'ready',viewer:'http://viewer'},fmt:String,say:x=>x,$:()=>notice,
  window:{},document:{},setTimeout,clearTimeout,
  URL:{createObjectURL:()=>'blob:'+(++urls),revokeObjectURL:u=>revoked.push(u)},
  button:(text,fn)=>{const b=el('button',text);b.onclick=fn;return b},
  row:(...x)=>{const r=el('div');r.append(...x);return r},
  group:(cls,...x)=>{const g=el('div','',cls);g.append(...x);return g},
  anchor:text=>el('a',text),
})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),page)
page.saveFile=(data,name)=>saved.push(name)
const settle=()=>new Promise(r=>setImmediate(r))
const sent=[]
let alive=true
const ask=wish=>new Promise((yes,no)=>sent.push({wish,yes,no}))
const cutOf=at=>({kind:'cut',type:'image/svg+xml',data:'',from_um:[at,0],to_um:[at,1],vertical_exaggeration:2})
const shot={type:'image/png',data:'',layers:['Metal 1']}
const view=(map)=>page.chipPictures({ask,name:k=>k,map},()=>alive)
const press=(part,text)=>part.all().find(n=>n.tag==='button'&&n.textContent===text).onclick()
const slider=part=>part.all().find(n=>n.tag==='input')
const move=(input,at)=>{input.value=at;input.onchange()}
const wishes=()=>sent.map(s=>s.wish.at??s.wish.kind)
;(async()=>{
BODY
})().then(()=>console.log('done'),e=>{console.error(e);process.exit(1)})
"""


class LithoTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        (self.root / "deps" / "lithoview").mkdir(parents=True)
        script = self.root / "deps" / "lithoview" / "lithoview"
        script.write_text(FAKE)
        for target, name, value in (
            (lab, "DEPS", self.root / "deps"),
            (litho, "PAGES", {}),
            (litho, "command", lambda work: [sys.executable, str(script)]),
            (studio, "HOME", self.root / "home"),
            (studio, "PROCESS", None),
            (studio, "ACTIVE_JOB", None),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        studio.initialize()

    def made(self, name="safe", task="ota", text="layout", member=None):
        folder = studio.workspace("") / "builds" / name
        folder.mkdir(parents=True)
        member = member or "results/" + (build.FINAL + f"gds/{task}.gds" if task in build.GATES else task + ".gds")  # fmt: skip
        with zipfile.ZipFile(folder / "verified.zip", "w") as z:
            z.writestr(member, text)
        info = dict(task=task, passed=True, archive=build.sha(folder / "verified.zip"))
        (folder / "build.json").write_text(json.dumps(info))
        return folder, info

    def test_an_inflight_picture_cannot_recreate_or_write_to_a_replacement_design(self):
        folder, info = self.made()

        def picture():
            return litho.view(folder, info["archive"][:16], lambda p: p.write_bytes(b"sample"), "sky130A", {"kind": "shot"})

        def replace(work, *args):
            folder.rename(folder.with_name("previous"))
            (folder / "litho" / litho.VERSION).mkdir(parents=True)
            (work / "shot.png").write_bytes(b"picture")
            return {}

        with patch.object(litho, "draw", replace), self.assertRaisesRegex(ValueError, "folder changed"):
            picture()
        self.assertFalse(list((folder / "litho" / litho.VERSION).iterdir()))
        folder.rename(folder.with_name("removed"))
        with self.assertRaises(FileNotFoundError):
            picture()
        self.assertFalse(folder.exists())

    def ask(self, **more):
        return studio.api(dict(op="build-litho", task="ota", id="safe") | more)

    def test_line_of_a_cut(self):
        box = [1, 2, 11, 22]
        self.assertEqual(litho.line(box, "x", 0.5), [1, 12, 11, 12])
        self.assertEqual(litho.line(box, "y", 0.25), [3.5, 2, 3.5, 22])

    def test_status_says_what_is_missing(self):
        self.assertEqual(litho.status(), "ready")
        (self.root / "deps" / "lithoview" / "lithoview").unlink()
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(litho.status(), "install")
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(litho.status(), "none")
        self.made()
        with self.assertRaisesRegex(ValueError, "Install the package"):
            self.ask(kind="shot")

    def test_each_picture_is_drawn_once_from_the_verified_file(self):
        folder, _ = self.made()
        with patch.object(litho, "draw", wraps=litho.draw) as draw:
            shot = self.ask(kind="shot")
            self.assertEqual(shot["type"], "image/png")
            self.assertEqual(shot["layers"], ["Metal 1"])
            said = base64.b64decode(shot["data"]).decode()
            self.assertTrue(said.startswith("shot layout.gds --tech sky130 -o shot.png"), said)
            self.assertEqual(self.ask(kind="shot"), shot)
            self.assertEqual(draw.call_count, 1)
            cut = self.ask(kind="cut", axis="y", at=0.25)
            self.assertEqual(cut["type"], "image/svg+xml")
            self.assertIn("--line 2.500,0.000,2.500,20.000", base64.b64decode(cut["data"]).decode())
            self.assertEqual(cut["vertical_exaggeration"], 3.21)
            self.assertEqual(draw.call_count, 3)
        self.assertEqual(sorted(p.name for p in (folder / "litho" / litho.VERSION).iterdir()),
                         ["cut-y-50.svg", "cut-y-50.svg.json", "shot.png", "shot.png.json"])  # fmt: skip

    def test_requests_that_are_refused(self):
        self.made()
        for bad in (dict(kind="movie"), dict(kind="cut", axis="z"), dict(kind="cut", at=2), dict(kind="cut", at=True), dict(kind="cut", at="0.5")):  # fmt: skip
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ask(**bad)
        self.made("light", "wdm4")
        with self.assertRaisesRegex(ValueError, "no layer stack"):
            self.ask(kind="shot", task="wdm4", id="light")
        self.made("radio", "lna10", member="results/lna10.s2p")
        with self.assertRaisesRegex(ValueError, "no layout file"):
            self.ask(kind="shot", task="lna10", id="radio")
        self.made("bad", text="broken")
        with self.assertRaisesRegex(ValueError, "could not draw this layout: no top cell"):
            self.ask(kind="shot", id="bad")
        folder, _ = self.made("changed")
        with zipfile.ZipFile(folder / "verified.zip", "a") as z:
            z.writestr("more", "x")
        with self.assertRaises(ValueError):
            self.ask(kind="shot", id="changed")

    def test_the_program_gets_no_network_and_no_file_of_the_person(self):
        with patch.object(sys, "platform", "darwin"), patch.object(litho.shutil, "which", return_value="/usr/bin/sandbox-exec"):  # fmt: skip
            line = COMMAND(Path('/tmp/a "b"'))
        self.assertEqual(line[:2], ["sandbox-exec", "-p"])
        self.assertIn("(deny network*)", line[2])
        self.assertIn("(deny file-write*)", line[2])
        self.assertIn(f'(deny file-read* (subpath "{Path.home()}"))', line[2])
        self.assertIn('(subpath "/tmp/a \\"b\\"")', line[2])
        with patch.object(sys, "platform", "linux"):
            self.assertEqual(len(COMMAND(Path("/tmp/a"))), 1)

    def test_the_3d_page_is_served_alone_and_may_reach_nothing(self):
        _, info = self.made()
        told = self.ask(kind="page")
        self.assertEqual(told["page"], f"/litho/{info['archive'][:16]}.html")
        saved = self.ask(kind="page", save=True)
        self.assertTrue(base64.b64decode(saved["data"]).decode().startswith("export layout.gds"))
        server = explorer.serve(8765)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        quiet = patch.object(explorer.Viewer, "log_message", lambda *a: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        base = f"http://127.0.0.1:{server.server_port}"
        with urllib.request.urlopen(base + told["page"]) as reply:
            rules = reply.headers["Content-Security-Policy"]
            self.assertTrue(reply.read().decode().startswith("export layout.gds"))
        self.assertTrue(rules.startswith("default-src 'none'; script-src 'unsafe-inline' blob:"))
        self.assertTrue(rules.endswith("frame-ancestors http://127.0.0.1:8765"))
        self.assertNotIn("connect-src", rules)
        for missing in ("/litho/0000000000000000.html", "/litho/../build.json", "/litho/" + info["archive"][:16]):
            with self.subTest(missing=missing), self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + missing)
            self.assertEqual(error.exception.code, 404)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class PicturesPageTest(unittest.TestCase):
    def page(self, body):
        source = Path(litho.__file__).with_name("layout.js")
        out = subprocess.run(["node", "-e", PAGE.replace("BODY", body), str(source)], capture_output=True, text=True, timeout=30)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "done"), out.stderr)

    def test_a_moving_cut_sends_one_request_at_a_time_and_then_only_the_last(self):
        self.page("""
        const part=view()
        press(part,'Cut through the layers')
        const input=slider(part)
        for(const at of [10,20,30,40,60,70])move(input,at)
        await settle()
        assert.deepEqual(wishes(),[0.5])
        sent[0].yes(cutOf(50))
        await settle()
        assert.deepEqual(wishes(),[0.5,0.7])
        assert.equal(part.all().filter(n=>n.tag==='img').length,0)
        sent[1].yes(cutOf(70))
        await settle()
        assert.equal(sent.length,2)
        assert.ok(part.text().includes('From (70, 0)'))
        """)

    def test_an_old_error_leaves_the_last_cut_alone_and_a_new_one_shows(self):
        self.page("""
        const part=view()
        press(part,'Cut through the layers')
        const input=slider(part)
        move(input,80)
        sent[0].no(Error('old trouble'))
        await settle()
        assert.ok(!part.text().includes('old trouble'))
        assert.deepEqual(wishes(),[0.5,0.8])
        sent[1].yes(cutOf(80))
        await settle()
        assert.ok(part.text().includes('From (80, 0)'))
        move(input,90)
        sent[2].no(Error('new trouble'))
        await settle()
        assert.ok(part.text().includes('new trouble'))
        assert.ok(!part.text().includes('From (80, 0)'))
        move(input,95)
        sent[3].yes(cutOf(95))
        await settle()
        assert.ok(part.text().includes('From (95, 0)')&&!part.text().includes('new trouble'))
        """)

    def test_another_kind_of_picture_replaces_the_cut_that_was_asked(self):
        for answer in ("yes(cutOf(50))", "no(Error('old trouble'))"):
            with self.subTest(answer=answer):
                self.page("""
                const part=view()
                press(part,'Cut through the layers')
                const input=slider(part)
                move(input,20)
                press(part,'Die shot')
                move(input,30) // A late event of the slider that is gone.
                sent[0].ANSWER
                await settle()
                assert.deepEqual(wishes(),[0.5,'shot'])
                assert.ok(part.text().includes('Drawing…')&&!part.text().includes('old trouble'))
                sent[1].yes(shot)
                await settle()
                assert.ok(part.text().includes('Metal 1'))
                assert.equal(sent.length,2)
                """.replace("ANSWER", answer))

    def test_the_map_is_not_covered_by_an_older_picture(self):
        self.page("""
        const maps=[]
        const part=view(()=>new Promise((yes,no)=>maps.push({yes,no})))
        press(part,'Die shot')
        maps[0].no(Error('old map trouble'))
        await settle()
        assert.ok(!part.text().includes('old map trouble'))
        press(part,'3D, layer by layer')
        press(part,'Where things are')
        maps[1].yes(el('p','the map'))
        await settle()
        sent[0].yes(shot)
        await settle()
        assert.deepEqual(wishes(),['shot'])
        assert.ok(part.text().includes('the map')&&!part.text().includes('Metal 1'))
        """)

    def test_a_page_that_was_left_sends_nothing_more(self):
        self.page("""
        const part=view()
        press(part,'Cut through the layers')
        move(slider(part),20)
        alive=false
        sent[0].yes(cutOf(50))
        await settle()
        assert.equal(sent.length,1)
        assert.equal(part.all().filter(n=>n.tag==='img').length,0)
        """)

    def test_saving_the_3d_page_survives_a_change_of_view(self):
        self.page("""
        const part=view()
        press(part,'3D, layer by layer')
        sent[0].yes({page:'/litho/a.html'})
        await settle()
        const save=part.all().find(n=>n.textContent==='Save the page')
        save.onclick()
        assert.equal(save.disabled,true)
        press(part,'Die shot')
        sent[1].yes({data:''})
        await settle()
        assert.deepEqual(saved,['3d.html'])
        assert.equal(save.disabled,false)
        """)


if __name__ == "__main__":
    unittest.main()
