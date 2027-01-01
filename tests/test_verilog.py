import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from harness import litho, projects, studio, verilog
from tests.test_structured_verdicts import mapped, receipt, seal


def draft(**more):
    return verilog.checked({**verilog.SAMPLE, **more})


PLACED = """UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 20000 10000 ) ;
ROW ROW_0 unithd 0 0 N DO 40 BY 1 STEP 460 0 ;
ROW ROW_1 unithd 0 2720 FS DO 40 BY 1 STEP 460 0 ;
COMPONENTS 9 ;
    - _1_ sky130_fd_sc_hd__dfxtp_1 + PLACED ( 1000 0 ) N ;
    - _2_ sky130_fd_sc_hd__dfxtp_1 + PLACED ( 9000 0 ) N ;
    - _3_ sky130_fd_sc_hd__dfxtp_1 + SOURCE TIMING + PLACED ( 1000 2720 ) FS ;
    - _4_ sky130_fd_sc_hd__dfxtp_1 + PLACED ( 9000 2720 ) FS ;
    - _5_ sky130_fd_sc_hd__nand2_1 + PLACED ( 0 0 ) N ;
    - wire7 sky130_fd_sc_hd__buf_2 + SOURCE TIMING + PLACED ( 17000 0 ) N ;
    - FILLER_0_1 sky130_fd_sc_hd__decap_3 + SOURCE DIST + PLACED ( 18000 0 ) N ;
    - TAP_1 sky130_fd_sc_hd__tapvpwrvgnd_1 + SOURCE DIST + FIXED ( 19000 0 ) N ;
    - ANTENNA_1 sky130_fd_sc_hd__diode_2 + PLACED ( 19500 0 ) N ;
END COMPONENTS
"""
GATES = r"""module t (clk, out);
 sky130_fd_sc_hd__dfxtp_1 _1_ (.CLK(clk),
    .Q(\mem[0][1] ));
 sky130_fd_sc_hd__dfxtp_1 _2_ (.CLK(clk),
    .Q(\mem[1][1] ));
 sky130_fd_sc_hd__dfxtp_1 _3_ (.CLK(clk),
    .Q(state));
 sky130_fd_sc_hd__dfxtp_1 _4_ (.CLK(clk),
    .Q(net12));
 sky130_fd_sc_hd__nand2_1 _5_ (.A(state),
    .Y(_00_));
endmodule
"""
AREAS = "".join(
    f'    cell ("sky130_fd_sc_hd__{name}") {{\n        area : {area};\n    }}\n'
    for name, area in (("dfxtp_1", 20.0192), ("nand2_1", 3.7536), ("buf_2", 5.0048), ("decap_3", 3.7536), ("diode_2", 2.5024))
)

# The page functions run with stand-ins for Studio's helpers and a server that answers from a list.
PAGE = r"""
const assert=require('node:assert/strict'),vm=require('node:vm')
const node=(tag,text='',cls='')=>{
  const n={tag,textContent:text,cls,children:[],dataset:{},style:{},value:'',isConnected:true,options:[],
    append(...x){n.children.push(...x)},prepend(...x){n.children.unshift(...x)},replaceChildren(...x){n.children=x},
    get valueAsNumber(){return this.value===''?NaN:Number(this.value)},
    add(){},setAttribute(){},scrollIntoView(){},focus(){},querySelectorAll:()=>[],
    all:()=>[n,...n.children.flatMap(c=>c?.all?c.all():[])]}
  return n
}
const button=(text,fn,cls)=>Object.assign(node('button',text,cls),{onclick:fn})
const group=(cls,...items)=>{const n=node('div','',cls);n.append(...items);return n}
const calls=[],notes=[],answers={}
const api=async(op,args)=>{
  calls.push([op,args])
  if(op==='doctor')return {eda:[],icarus:false}
  if(op==='hdl-look')return {found:null,mark:'m'}
  if(op==='hdl-save')return true
  const next=answers[op].shift()
  if(next instanceof Error)throw next
  return next
}
const files={design:'',bench:'',goal:'',mhz:50,kit:'sky130A',top:'',clock:'',tb:''}
const offer=id=>({id,name:'codex',design:id+' design',bench:'b',notes:id})
const base={draft:files,found:null,mark:'m',runs:[],warnings:[],run:null,proposal:null}
const meter=()=>Object.assign(node('meter'),{show(){}})
const page=vm.createContext({el:node,button,group,row:(...x)=>group('row',...x),api,revision:1,say:x=>x,names:{codex:'Codex'},
  draftKey:(...args)=>JSON.stringify(args),assistantDrafts:new Map(),designProvider:()=>'codex',changeDesignProvider(){},
  state:{projects:['p']},project:'p',workMeter:meter,Option:function(){},lengthNote(){},pageNote:x=>notes.push(x),
  benchSelect:()=>node('select'),deviceInput:()=>node('input'),fileButton:x=>x,titled:x=>x,language:'en',frameLab:'',
  setTimeout:()=>0,clearTimeout(){},matchMedia:()=>({matches:true}),document:{},window:{}})
vm.runInContext(require('node:fs').readFileSync(0,'utf8'),page)
const settle=()=>new Promise(done=>setImmediate(done))
;(async()=>{
  const c=node('main'),shown=text=>c.all().filter(n=>n.textContent===text)
  answers['hdl-read']=[{...base,run:{id:'r',state:'Running',layout:false,seconds:1,share:0,stages:[]}}]
  page.hdlPage(c,{project:'',block:''})
  await settle()
  const stop=shown('Stop')[0]
  answers['hdl-stop']=[Error('Not yet'),{...base,proposal:offer('first')}]
  await stop.onclick()
  assert.equal(stop.disabled,false)
  assert.equal(shown('Not yet')[0].hidden,false)
  await stop.onclick()
  assert.equal(shown('Stop').length,0)
  // Another answer arrived after this page showed the first one.
  answers['hdl-decide']=[Error('Offline'),{...base,proposal:offer('second')},{...base}]
  await shown('Discard')[0].onclick()
  assert.deepEqual(notes,['Offline'])
  await shown('Discard')[0].onclick()
  assert.equal(shown('second').length,1)
  const take=shown('Use these files')[0]
  await Promise.all([take.onclick(),take.onclick()])
  assert.equal(shown('second').length,0)
  assert.deepEqual(calls.filter(([op])=>op==='hdl-decide').map(([,args])=>args.proposal),['first','first','second'])
  assert.ok(c.all().some(n=>n.value==='second design'))
})().catch(error=>{console.error(error);process.exit(1)})
"""


class VerilogTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve() / "files"

    def test_two_tabs_cannot_overwrite_a_draft_with_a_stale_save_or_run(self):
        def editor(op, **more):
            return verilog.api("", self.home, dict(op="hdl-" + op, **more), "A 50 MHz register")

        first = editor("read")
        base = first["draft_version"]
        second = editor("save", draft=draft(), base_version=base)
        # A dropped reply does not prevent safely repeating the same save.
        self.assertEqual(second, editor("save", draft=draft(), base_version=base))
        self.assertEqual(editor("read")["draft_version"], second["draft_version"])
        files = draft(goal="New description")
        self.assertEqual(verilog.mark(files), verilog.mark(draft()))
        changed = editor("save", draft=files, base_version=second["draft_version"])
        self.assertNotEqual(changed, second)
        with self.launched() as (made, _):
            for operation in ("save", "run", "layout"):
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, "another tab"):
                    editor(operation, draft=draft(), base_version=second["draft_version"])
                self.assertEqual(editor("read")["draft"], files)
            self.assertFalse(made)
            started = editor("run", draft=files, base_version=changed["draft_version"])
            self.assertEqual(started["draft_version"], changed["draft_version"])
            self.assertEqual(len(made), 1)

    def test_layout_preserves_pre_layout_transcript_even_after_an_interruption(self):
        self.home.mkdir()
        with verilog.run_log(self.home, False, False) as stream:
            stream.write("RTL and gates\n")
        for retry in (False, False, True):
            with verilog.run_log(self.home, True, retry) as stream:
                stream.write(f"Layout retry={retry}\n")
            self.assertEqual((self.home / "test.log").read_text(), "RTL and gates\n")
        self.assertEqual((self.home / "log.txt").read_text(), "Layout retry=True\n")

    def test_models_and_pictures_do_not_hold_the_studio_lock(self):
        for op in ("hdl-ask", "hdl-litho"):
            with self.subTest(op=op):
                self.leaves_studio_free(op)

    def leaves_studio_free(self, op):
        body = json.dumps(dict(op=op)).encode()
        handler = mock.Mock(path="/api", rfile=io.BytesIO(body), headers={
            "Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000",
            "Content-Length": str(len(body)), "Content-Type": "application/json",
        })
        handler.server.server_port = 8000
        entered, finish = threading.Event(), threading.Event()

        def delayed(req):
            entered.set()
            finish.wait(5)
            return {}

        with mock.patch.object(studio, "api", side_effect=delayed):
            worker = threading.Thread(target=studio.Handler.do_POST, args=(handler,))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(studio.STATE_LOCK.acquire(timeout=0.5))
                studio.STATE_LOCK.release()
            finally:
                finish.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            handler.send_body.assert_called_once_with(b"{}", "application/json")

    def test_a_late_answer_never_recreates_a_removed_design_or_writes_to_its_replacement(self):
        opts = draft(goal="an SPI slave", design="", bench="")
        req = dict(op="hdl-review", name="codex", draft=opts)
        with mock.patch.object(verilog.context, "scan"):
            token = verilog.ask("", self.home, req)["token"]
            req.update(op="hdl-ask", accounts={"codex": "a"}, token=token)
            for replaced in (False, True):
                original = self.home.with_name(f"earlier-{replaced}")

                def delayed(*_):
                    with self.assertRaisesRegex(ValueError, "already working"):
                        verilog.ask("", self.home, req)
                    self.home.rename(original)
                    if replaced:
                        self.home.mkdir()
                    return dict(design=verilog.EXAMPLE, bench=verilog.EXAMPLE_BENCH)

                with mock.patch.object(verilog.assistant, "ask", side_effect=delayed) as invoked:
                    with self.assertRaisesRegex(ValueError, "folder changed"):
                        verilog.ask("", self.home, req)
                    invoked.assert_called_once()
                self.assertNotIn(self.home, verilog.ASKING)
                self.assertEqual(self.home.exists(), replaced)
                for path in (original, self.home):
                    self.assertFalse((path / "proposal.json").exists())

    def test_a_project_removed_during_the_secret_scan_is_not_created_again(self):
        root = self.home.with_name("project")
        design = root / "blocks/one/verilog"
        design.mkdir(parents=True)
        opts = draft(goal="an SPI slave", design="", bench="")
        req = dict(op="hdl-review", name="codex", draft=opts)
        with mock.patch.object(verilog.context, "scan"):
            req.update(token=verilog.ask("", design, req)["token"], op="hdl-ask", accounts={"codex": "a"})
        removed = root.with_name("removed")
        with (mock.patch.object(verilog.context, "scan", side_effect=lambda _: root.rename(removed)) as scan,
              mock.patch.object(verilog.assistant, "ask") as model):
            # Removed during the scan, then before the request took the design.
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "No request was sent"):
                    verilog.ask("", design, req)
                self.assertFalse(root.exists())
            scan.assert_called_once()
            model.assert_not_called()
        self.assertFalse(verilog.ASKING)
        self.assertEqual(list((removed / "blocks/one/verilog").iterdir()), [])

    def test_deciding_on_a_proposal_keeps_a_newer_answer(self):
        verilog.keep(self.home, draft())
        path = self.home / "proposal.json"
        api = lambda **more: verilog.api("", self.home, dict(op="hdl-decide", **more))["proposal"]

        def offer(notes):
            with verilog.proposal_target(self.home) as (_, store):
                store(dict(id=notes, name="codex", design="", bench="", notes=notes))

        offer("first")
        offer("second")
        for stale in (dict(proposal="first"), dict(proposal=None), {}):
            self.assertEqual(api(**stale)["notes"], "second")
        self.assertIsNone(api(proposal="second"))
        self.assertIsNone(api(proposal="second"))
        # A proposal saved by an earlier version has no ID.
        path.write_text(json.dumps(dict(name="codex", design="", bench="", notes="old")))
        self.assertEqual(api(proposal="first")["notes"], "old")
        self.assertIsNone(api(proposal=None))

    def test_same_second_retries_are_always_listed_newest_first(self):
        now = datetime(2026, 12, 31, 23, 59, 59)
        with mock.patch.object(verilog, "datetime", wraps=datetime) as clock, mock.patch.object(verilog.uuid, "uuid4") as uid:
            clock.now.return_value = now
            paths = []
            for suffix in ("fffffe", "000000", "000001", "000000"):
                uid.return_value.hex = suffix
                paths.append(verilog.new_test(self.home, draft()))
            self.assertEqual(verilog.runs(self.home), paths[::-1])
            self.assertEqual(len(set(paths)), 4)
            self.assertTrue(all(verilog.RUN.fullmatch(p.name) for p in paths))

    def test_stop_uses_the_launched_container_when_settings_are_damaged(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = lambda **kw: setattr(process.poll, "return_value", 0)
        with (mock.patch.object(verilog, "ACTIVE", {}), mock.patch.object(verilog, "LIVE", {}),
              mock.patch.object(verilog.subprocess, "Popen", return_value=process) as launch,
              mock.patch.object(verilog.subprocess, "run") as docker, mock.patch.object(verilog.cli, "image_for", return_value="sample"),
              mock.patch.object(verilog.cli, "image_id", return_value="sha256:" + "1" * 64),
              mock.patch.object(verilog.cli, "run_as", return_value=[]), mock.patch.object(verilog.provenance, "local", return_value={})):
            verilog.start(self.home, draft())
            path, = verilog.runs(self.home)
            command = launch.call_args.args[0]
            name = command[command.index("--name") + 1]
            (path / "info.json").write_text('{"container": "unrelated"}')
            with mock.patch.object(verilog.context, "save") as save:
                self.assertEqual(verilog.read(self.home)["run"]["state"], "Running")
                save.assert_not_called()
                stopped = verilog.stop(self.home)
            self.assertEqual(docker.call_args.args[0], ["docker", "kill", name])
            self.assertFalse(verilog.running())
            self.assertEqual(stopped["run"]["verdict"], "incomplete")
            self.assertTrue((path / "task/design/design.v").is_file())

    @contextlib.contextmanager
    def launched(self):
        """Tests that start without Docker. Each entry has the process and a result to write when it ends."""
        made = []

        def launch(*_, **__):
            process = mock.Mock()
            process.poll.return_value = None
            made.append(process)
            return process

        with (mock.patch.dict(verilog.ACTIVE, {}, clear=True), mock.patch.dict(verilog.LIVE, {}, clear=True),
              mock.patch.object(verilog.subprocess, "Popen", side_effect=launch),
              mock.patch.object(verilog.subprocess, "run") as docker, mock.patch.object(verilog.cli, "image_for", return_value="sample"),
              mock.patch.object(verilog.cli, "image_id", return_value="sha256:" + "1" * 64),
              mock.patch.object(verilog.cli, "run_as", return_value=[]), mock.patch.object(verilog.provenance, "local", return_value={})):
            yield made, docker

    def passing(self, files):
        return seal(dict(test_mark=verilog.mark(files), simulation=receipt(25), gates=mapped(25), lint=[], step="",
                         synthesis=dict(cells=10, flops=2, latches=[], area_um2=5.0),
                         timing=dict(unclocked=0, loops=0, generated=0, gated=0, loose=[], slow=dict(setup=1, period=5),
                                     typical=dict(setup=2, period=4))))

    def test_stop_keeps_an_outcome_that_was_already_measured(self):
        files = draft()
        good = self.passing(files)
        failed = dict(test_mark=good["test_mark"], lint=[], step="", simulation=dict(verdict="fail", lines=["SILICO_RESULT FAIL"]))
        gates = dict(good, step="timing", gates=dict(verdict="fail", lines=["SILICO_RESULT FAIL"]))
        gates.pop("timing")
        outcomes = dict(
            failed=(json.dumps(failed), True), stopped=(json.dumps(dict(failed, stopped=dict(step="synthesis", text="error"))), True),
            passed=(json.dumps(good), True), gates=(json.dumps(seal(gates)), True), truncated=("{", True), wrong_type=("[]", True),
            started=(json.dumps(dict(step="synthesis", test_mark=good["test_mark"], simulation=receipt(25))), False),
            timing=(json.dumps(seal(dict({k: v for k, v in good.items() if k != "timing"}, step="timing"))), False), nothing=(None, False))
        for name, (text, kept) in outcomes.items():
            with self.subTest(outcome=name), self.launched() as (made, _):
                shutil.rmtree(self.home, ignore_errors=True)
                verilog.start(self.home, files)
                first, = verilog.runs(self.home)
                (first / "result.json").write_text(json.dumps(good))
                made[0].poll.return_value = 0
                self.assertEqual(verilog.state(first)["verdict"], "pass")
                verilog.start(self.home, files)
                latest = verilog.runs(self.home)[0]

                def finish(**_):
                    if text is not None:
                        (latest / "result.json").write_text(text)
                    made[1].poll.return_value = 0

                made[1].wait.side_effect = finish
                verilog.stop(self.home)
                self.assertEqual((latest.exists(), first.exists()), (kept, True))
                self.assertEqual(verilog.matching_test(self.home, verilog.mark(files))[0], latest if kept else first)
                if kept and name != "passed":
                    with self.assertRaisesRegex(ValueError, "Test this version first"):
                        verilog.start(self.home, files, layout=True)

    def test_stop_repeats_until_the_container_exists_and_can_be_retried(self):
        files = draft()
        with self.launched() as (made, docker), mock.patch.object(verilog.time, "monotonic") as clock:
            clock.return_value = 0
            verilog.start(self.home, files)
            path, = verilog.runs(self.home)

            def missing(timeout):
                clock.return_value += timeout
                raise subprocess.TimeoutExpired("docker", timeout)

            made[0].wait.side_effect = missing
            with self.assertRaisesRegex(ValueError, "Press Stop again"):
                verilog.stop(self.home)
            self.assertLessEqual(clock.return_value, 21)
            self.assertGreater(docker.call_count, 5)
            self.assertTrue(path.exists() and verilog.alive(path))
            # The next Stop finds the container on its third try.
            docker.reset_mock()

            def created(timeout):
                if docker.call_count < 3:
                    missing(timeout)
                made[0].poll.return_value = 0

            made[0].wait.side_effect = created
            self.assertIsNone(verilog.stop(self.home)["run"])
            self.assertEqual(docker.call_count, 3)
            self.assertEqual(len({tuple(c.args[0]) for c in docker.call_args_list}), 1)
            self.assertFalse(path.exists())

            # A Docker client that does not answer has the same limit.
            verilog.start(self.home, files)
            docker.side_effect = lambda *_, timeout, **__: missing(timeout)
            with self.assertRaisesRegex(ValueError, "Press Stop again"):
                verilog.stop(self.home)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_page_can_stop_again_and_binds_its_decision(self):
        source = (Path(verilog.__file__).with_name("verilog.js")).read_text()
        found = subprocess.run(["node", "-e", PAGE], input=source, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(found.returncode, 0, found.stderr[-2000:])

    def test_stopping_a_layout_keeps_the_test_exportable_and_ready_to_restart(self):
        files = draft()
        process = mock.Mock()
        process.poll.return_value = None
        with (mock.patch.dict(verilog.ACTIVE, {}, clear=True), mock.patch.object(verilog.subprocess, "Popen", return_value=process),
              mock.patch.object(verilog.subprocess, "run") as docker, mock.patch.object(verilog.cli, "image_for", return_value="sample"),
              mock.patch.object(verilog.cli, "image_id", return_value="sha256:" + "1" * 64),
              mock.patch.object(verilog.cli, "run_as", return_value=[]), mock.patch.object(verilog.provenance, "local", return_value={})):
            verilog.start(self.home, files)
            path = verilog.runs(self.home)[0]
            original = json.loads((path / "task/job.json").read_text())
            found = seal(dict(test_mark=verilog.mark(files), simulation=receipt(25), gates=mapped(25), lint=[], step="",
                              synthesis=dict(cells=10, flops=2, latches=[], area_um2=5.0),
                              timing=dict(unclocked=0, loops=0, generated=0, gated=0, loose=[], slow=dict(setup=1, period=5),
                                          typical=dict(setup=2, period=4))))
            (path / "result.json").write_text(json.dumps(found))
            (path / "log.txt").write_text("RTL and gates\n")
            process.poll.return_value = 0
            self.assertEqual(verilog.state(path)["verdict"], "pass")
            for optimize in (True, False):
                active = mock.Mock()
                active.poll.return_value = None
                active.wait.side_effect = lambda **kw: setattr(active.poll, "return_value", 0)
                verilog.subprocess.Popen.return_value = active
                verilog.start(self.home, files, True, optimize_corners=optimize)
                self.assertTrue(verilog.alive(path))
                (path / "log.txt").write_text("Partial layout\n")
                verilog.stop(self.home)
                self.assertEqual(docker.call_args.args[0][:2], ["docker", "kill"])
                self.assertEqual(json.loads((path / "task/job.json").read_text()), original)
                self.assertEqual(verilog.state(path)["verdict"], "pass")
                self.assertEqual((path / "test.log").read_text(), "RTL and gates\n")
                self.assertIn("result.json", verilog.export_files(self.home, path.name))
            (path / "task/job.json").write_text(json.dumps({**original, "expected_checks": 1}))
            with self.assertRaisesRegex(ValueError, "changed test settings"):
                verilog.start(self.home, files, True)
            self.assertFalse(verilog.running())

    def test_cancelled_layout_retry_does_not_replace_an_open_layout_with_a_pass(self):
        files = draft()
        with self.launched() as (made, _):
            verilog.start(self.home, files)
            path, = verilog.runs(self.home)
            good = self.passing(files)
            (path / "result.json").write_text(json.dumps(good))
            (path / "log.txt").write_text("RTL and gates\n")
            made[-1].poll.return_value = 0
            verilog.start(self.home, files, True)
            data = json.dumps(dict(good, layout=dict(finished=False, drc_errors=2, setup_ns=-1.2)))
            (path / "layout/result.json").write_text(data)
            made[-1].poll.return_value = 0
            before = verilog.state(path)
            self.assertNotEqual(before["verdict"], "pass")
            for corners in (True, False):
                verilog.start(self.home, files, True, optimize_corners=corners)
                retry, original = verilog.runs(self.home)
                self.assertEqual(original, path)
                self.assertEqual(verilog.run_info(retry)["previous_layout"], path.name)
                partial = "layout/runs/first/final/metrics.json"
                if corners:
                    (retry / partial).parent.mkdir(parents=True)
                    (retry / partial).write_text("first attempt")
                process = made[-1]
                process.wait.side_effect = lambda **kw: setattr(process.poll, "return_value", 0)
                after = verilog.stop(self.home)["run"]
                self.assertEqual((after["id"], after["verdict"], after["open"]), (path.name, before["verdict"], before["open"]))
                self.assertEqual(verilog.standing(self.home)["verdict"], before["verdict"])
                self.assertEqual((path / "layout/result.json").read_text(), data)
                self.assertEqual(verilog.matching_test(self.home, good["test_mark"])[0], path)
                if corners:
                    preserved, = retry.parent.glob(f".stopped-{retry.name}-*")
                    self.assertEqual((preserved / partial).read_text(), "first attempt")

    def test_late_stop_preserves_layout_diagnostics_and_damaged_records(self):
        files = draft()
        good = self.passing(files)
        failure = dict(good, stopped=dict(step="layout", text="placement failed"))
        for saved in (json.dumps(failure), "{"):
            with self.subTest(damaged=saved == "{"), self.launched() as (made, _):
                verilog.start(self.home, files)
                path = verilog.runs(self.home)[0]
                (path / "result.json").write_text(json.dumps(good))
                (path / "log.txt").write_text("RTL and gates\n")
                made[-1].poll.return_value = 0
                self.assertEqual(verilog.state(path)["verdict"], "pass")
                verilog.start(self.home, files, True)
                process = made[-1]
                process.wait.side_effect = lambda **kw: setattr(process.poll, "return_value", 0)
                record = path / "layout/result.json"
                record.write_text(saved)
                verilog.stop(self.home)
                self.assertEqual(record.read_text(), saved)
                actual = verilog.state(path)
                if saved == "{":
                    self.assertEqual(actual["verdict"], "incomplete")
                    self.assertIn("layout_record", actual["open"])
                else:
                    self.assertEqual(actual["verdict"], "stopped")
                    self.assertEqual(actual["result"]["stopped"], failure["stopped"])

    def test_layout_refuses_a_linked_transcript(self):
        self.home.mkdir()
        private = self.home / "untouched"
        private.write_text("unchanged")
        (self.home / "log.txt").symlink_to(private)
        with self.assertRaises(ValueError):
            verilog.run_log(self.home, True, False)
        self.assertEqual(private.read_text(), "unchanged")

    def made(self, found, files=None, layout=None):
        """One finished run on disk."""
        files = files or draft()
        path = self.home / "runs" / "20261217-200000-abcdef"
        (path / "task/design").mkdir(parents=True)
        (path / "task/design/design.v").write_text(files["design"])
        (path / "task/tb.v").write_text(files["bench"])
        info = dict(job=verilog.job(files), mark=verilog.mark(files), began="2026-12-17T20:00:00", started="2026-12-17T20:00:00",
                    draft=files, image="image:1", layout=bool(layout), container="x")  # fmt: skip
        (path / "info.json").write_text(json.dumps(info))
        (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=bool(layout))))
        found["test_mark"] = info["mark"]
        seal(found)
        (path / "result.json").write_text(json.dumps(found))
        if layout:
            (path / "layout").mkdir()
            (path / "layout/result.json").write_text(json.dumps({**found, "layout": layout}))
        verilog.keep(self.home, files)
        return path

    def test_reads_the_files(self):
        found = verilog.look(draft())
        self.assertEqual((found["top"], found["clocks"][0], found["benches"], found["uses"]), ("spi_regs", "clk", ["spi_regs_tb"], True))
        # The main module is the one that nothing else uses. Comments do not count.
        text = "module part(input a, output b); endmodule\n// top2 u(\nmodule top #(parameter N = 2) (input wire ck, input [3:0] a);\n part #(.X(1)) u1 (a[0], b); part u2 (a[1], b);\nendmodule"
        found = verilog.look(draft(design=text, bench="module t; top dut(); endmodule"))
        self.assertEqual((found["top"], found["clocks"], found["modules"]), ("top", [], ["part", "top"]))
        # A circuit without registers has no clock.
        self.assertEqual(verilog.look(draft(design="module add(input [3:0] a, b, output [4:0] s); assign s = a + b; endmodule"))["clocks"], [])

    def test_says_what_is_missing(self):
        for more, said in (
            (dict(design=""), "no module"), (dict(bench=""), "Add a testbench"), (dict(bench="// nothing"), "no module of its own"),
            (dict(design='`include "x.v"\n' + verilog.EXAMPLE), "include"), (dict(bench="module t; other dut(); endmodule"), "does not use"),
        ):  # fmt: skip
            with self.assertRaisesRegex(ValueError, said):
                verilog.job(draft(**more))
        for more in (dict(mhz=0), dict(mhz="50"), dict(kit="other"), dict(top="a;b"), dict(design="x" * 200_001)):
            with self.assertRaises(ValueError):
                draft(**more)

    def test_the_request_sets_the_clock_and_the_kit(self):
        self.assertEqual(verilog.fresh("UART at 12,5 MHz on IHP")["mhz"], 12.5)
        self.assertEqual(verilog.fresh("UART at 12,5 MHz on IHP")["kit"], "ihp-sg13g2")
        self.assertEqual(verilog.fresh("a 0.2 GHz counter")["mhz"], 200)
        self.assertEqual((verilog.fresh("a counter")["mhz"], verilog.fresh("a counter")["kit"]), (50, "sky130A"))

    def test_connections_match_between_testbench_and_routed_gates(self):
        prefix = "module tb; // spi_regs ignored(clk);\n"
        def job(text):
            return verilog.job(draft(bench=prefix + text + " endmodule"))

        with self.assertRaisesRegex(ValueError, "by name"):
            job("spi_regs dut(clk, rst_n, a, b, d, z, y);")
        with self.assertRaisesRegex(ValueError, "by name"):
            job("spi_regs first(.clk(clk)), second(clk);")
        with self.assertRaisesRegex(ValueError, "parameters"):
            job("spi_regs #(.N(2)) dut(.clk(clk));")
        with self.assertRaisesRegex(ValueError, "parameters"):
            job("spi_regs dut(.clk(clk)); defparam dut.N = 2;")
        with self.assertRaisesRegex(ValueError, "by name"):
            job("spi_regs dut[3:0](clk);")
        self.assertEqual(job("spi_regs dut ( .clk(clk), .led({a, b}) );")["top"], "spi_regs")
        self.assertEqual(job("spi_regs dut(.*);")["top"], "spi_regs")

    def test_selected_bench_must_instantiate_the_design(self):
        bench = """
        module wrapper; spi_regs u(.clk(clk)); endmodule
        module valid; wrapper w(); endmodule
        module different; wire spi_regs; initial $display("PASS"); endmodule
        module old; spi_regs u(clk); endmodule
        """
        self.assertEqual(verilog.job(draft(bench=bench, tb="valid"))["bench"], "valid")
        with self.assertRaisesRegex(ValueError, "does not use"):
            verilog.job(draft(bench=bench, tb="different"))
        with self.assertRaisesRegex(ValueError, "by name"):
            verilog.job(draft(bench=bench, tb="old"))
        with self.assertRaisesRegex(ValueError, "does not use"):
            verilog.job(draft(bench='module test; /* spi_regs u(); */ initial $display("spi_regs u();"); endmodule'))

    def test_verdicts(self):
        good = dict(step="", simulation=receipt(25), gates=mapped(25), timing=dict(slow=dict(setup=1.0, period=4.0)))
        self.assertEqual(verilog.verdict(good, None), "pass")
        self.assertEqual(verilog.verdict({**good, "timing": dict(slow=dict(setup=-0.1, period=21))}, None), "slow")
        self.assertEqual(verilog.verdict({**good, "gates": dict(verdict="fail")}, None), "gates")
        self.assertEqual(verilog.verdict({**good, "simulation": dict(verdict="silent")}, None), "unchecked")
        self.assertEqual(verilog.verdict({**good, "simulation": dict(verdict="endless")}, None), "fails")
        clean = dict(drc_errors=0, klayout_errors=0, lvs_errors=0, route_errors=0, antenna_errors=0, slew_errors=0, cap_errors=0, fanout_errors=0, finished=True, flow_errors=0, setup_ns=1.0, hold_ns=0.1, gates="pass", gate_result=receipt(25))
        self.assertEqual(verilog.clean_layout(clean), [])
        # A check without a number did not run, so the layout is not clean.
        self.assertEqual(verilog.clean_layout({**clean, "lvs_errors": None}), ["lvs_errors"])
        self.assertEqual(verilog.clean_layout({**clean, "setup_ns": -0.5, "gates": "fail"}), ["setup_ns", "gates"])

    def test_signals_over_the_quality_limits_do_not_make_a_layout_wrong(self):
        clean = dict(drc_errors=0, klayout_errors=0, lvs_errors=0, route_errors=0, antenna_errors=0, slew_errors=0, cap_errors=0, fanout_errors=0, finished=True, flow_errors=0, setup_ns=1.0, hold_ns=0.1, gates="pass", gate_result=receipt(25))
        self.assertEqual(verilog.layout_state(clean), "clean")
        self.assertEqual(verilog.layout_state({**clean, "slew_errors": 3, "cap_errors": 4}), "limits")
        self.assertEqual(verilog.layout_state({**clean, "slew_errors": 3, "lvs_errors": 1}), "open")
        self.assertEqual(verilog.layout_state({**clean, "cap_errors": 4, "setup_ns": -0.2}), "open")

    def test_a_finished_layout_shows_where_its_parts_are_and_how_it_looks(self):
        good = {"simulation": {"verdict": "pass", "lines": ["PASS"]}, "gates": {"verdict": "pass", "lines": ["PASS"]}, "timing": {}}
        path = self.made(good, layout=dict(gates="pass"))
        ask = lambda op, **more: verilog.api(None, self.home, dict(op=op, run=path.name, **more))  # noqa: E731
        for op in ("hdl-places", "hdl-litho"):
            with self.assertRaisesRegex(ValueError, "no finished layout"):
                ask(op, kind="shot")
        final = path / "layout/runs/full/final"
        for kind in ("def", "nl", "klayout_gds"):
            (final / kind).mkdir(parents=True)
        (final / "def/t.def").write_text(PLACED)
        (final / "nl/t.nl.v").write_text(GATES)
        (final / "klayout_gds/t.klayout.gds").write_bytes(b"shapes")
        with self.assertRaisesRegex(ValueError, "Cell sizes"):
            ask("hdl-places")
        (path / "typical.lib").write_text(AREAS)
        found = ask("hdl-places")
        self.assertEqual((found["width"], found["height"], found["row"]), (20, 10, 2.72))
        # An array is one name, a renamed register is among the others, and filler, taps and antennas are left out.
        self.assertEqual([(g["kind"], g["name"], g["cells"]) for g in found["groups"]],
                         [("register", "mem", 2), ("register", "state", 1), ("register", "", 1), ("logic", "", 1), ("buffer", "", 1)])  # fmt: skip
        self.assertEqual(found["groups"][0]["boxes"], [1, 0, 7.36, 9, 0, 7.36])
        self.assertAlmostEqual(sum(g["share"] for g in found["groups"]), 1, 3)
        (final / "def/t.def").unlink()
        self.assertEqual(ask("hdl-places"), found)

        def draw(work, *args):
            self.assertEqual((work / "layout.gds").read_bytes(), b"shapes")
            self.assertEqual(args[args.index("--tech") + 1], "sky130")
            (work / args[args.index("-o") + 1]).write_text("picture")
            return {"layers": ["Metal 5"]}

        with mock.patch.object(litho, "status", return_value="ready"), mock.patch.object(litho, "draw", draw), mock.patch.object(litho, "PAGES", {}):
            self.assertEqual(ask("hdl-litho", kind="shot")["layers"], ["Metal 5"])
            self.assertRegex(ask("hdl-litho", kind="page")["page"], r"^/litho/[a-f0-9]{16}\.html$")
        self.assertTrue((path / "layout/litho").is_dir())

    def test_viewer_uses_the_exported_geometry_and_detects_a_changed_layout(self):
        path = self.made(dict(simulation=receipt(25), gates=mapped(25)), layout={"gates": "pass"})
        info = json.loads((path / "info.json").read_text())
        info["recipe_sha256"] = verilog.fingerprint(verilog.RECIPE / "run.py")
        final = path / "layout/runs/full/final"
        for folder in ("gds", "klayout_gds"):
            (final / folder).mkdir(parents=True)
        name = f"gds/{info['job']['top']}.gds"
        gds = final / name
        gds.write_bytes(b"selected geometry")
        (final / "klayout_gds/t.klayout.gds").write_bytes(b"unverified preview")
        digest = verilog.fingerprint(gds)
        (path / "layout/result.json").write_text(json.dumps({"layout": {
            "gds_sha256": digest, "output_sha256": {name: digest}}}))
        self.assertEqual(verilog.drawing_bytes(path, info), b"selected geometry")
        gds.write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "GDS differs"):
            verilog.drawing_bytes(path, info)
        gds.rename(final / "before.gds")
        gds.symlink_to(final / "before.gds")
        with self.assertRaisesRegex(ValueError, "no finished layout"):
            verilog.drawing_bytes(path, info)

    def test_a_running_layout_says_how_far_the_wires_are(self):
        work = self.home / "layout"
        early, wires = work / "runs/full/39-openroad-globalrouting", work / "runs/full/45-openroad-detailedrouting"
        for step in (early, wires):
            step.mkdir(parents=True)
            (step / "state_in.json").write_text("{}")
        os.utime(wires / "state_in.json", (time.time() - 300, time.time() - 300))
        info = dict(layout=True)
        first = "+ detailed_route -verbose 1\n[INFO DRT-0195] Start 0th optimization iteration.\n    Completing 100% with 23157 violations.\n[INFO DRT-0199]   Number of violations = 23157.\n"
        (wires / "openroad-detailedrouting.log").write_text(first + "[INFO DRT-0195] Start 1st optimization iteration.\n    Completing 40% with 14738 violations.\n")
        rows, share = verilog.stages(work, info, {})
        now = next(r for r in rows if not r["finished"])
        self.assertEqual((now["label"], now["turn"], now["left"]), ("Routing", 2, 14738))
        self.assertTrue(295 <= now["spent"] <= 330)
        self.assertEqual(share, round(2 / 80, 2))
        # After a repair the wires are drawn again: the numbers of the first drawing are over.
        with (wires / "openroad-detailedrouting.log").open("a") as log:
            log.write("[INFO DRT-0199]   Number of violations = 0.\n+ repair_antennas\n+ detailed_route -verbose 1\n[INFO DRT-0165] Start pin access.\n")
        now = next(r for r in verilog.stages(work, info, {})[0] if not r["finished"])
        self.assertNotIn("turn", now)
        self.assertNotIn("left", now)
        # A step without a log of wires only says how long it has run.
        wires.rename(work / "runs/full/38-openroad-stamidpnr-2")
        early.rename(work / "runs/full/35-openroad-cts")
        now = next(r for r in verilog.stages(work, info, {})[0] if not r["finished"])
        self.assertEqual((now["label"], "turn" in now, "spent" in now), ("Routing", False, True))

    def test_results_belong_to_their_files(self):
        good = dict(step="", simulation=receipt(25), gates=mapped(25), synthesis=dict(area_um2=10, cells=5, flops=1, latches=[]),
                    timing=dict(slow=dict(setup=1.0, period=4.0), typical=dict(setup=2.0, period=2.0), path=dict(ends=[], lines=[]), loose=[]))  # fmt: skip
        path = self.made(good)
        data = verilog.read(self.home)
        self.assertEqual((data["run"]["verdict"], data["run"]["mark"] == data["mark"], data["runs"][0]["layout"]), ("pass", True, None))
        verilog.keep(self.home, draft(mhz=80))
        self.assertNotEqual(verilog.read(self.home)["mark"], data["run"]["mark"])
        # Only a version that was tested is laid out.
        with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), self.assertRaisesRegex(ValueError, "Test this version first"):
            verilog.start(self.home, draft(mhz=80), layout=True)
        self.assertEqual(verilog.api("", self.home, dict(op="hdl-files", run=path.name))["mhz"], 50)
        for bad in ("../x", "20261217-200000-000000"):
            with self.assertRaises(ValueError):
                verilog.one(self.home, bad)

    def test_restore_refuses_settings_copied_from_another_run_of_the_same_files(self):
        for change in (dict(mhz=25), dict(kit="ihp-sg13g2"), dict(expected_checks=24)):
            for digest in (True, False):
                with self.subTest(change=change, digest=digest):
                    shutil.rmtree(self.home, ignore_errors=True)
                    path = self.made(dict(simulation=receipt(25), gates=mapped(25)))
                    restore = lambda path=path: verilog.api("", self.home, dict(op="hdl-files", run=path.name))
                    save = verilog.save_info if digest else lambda path, info: (path / "info.json").write_text(json.dumps(info))
                    info = verilog.run_info(path)
                    if digest:
                        (path / "task/run.py").write_bytes((verilog.RECIPE / "run.py").read_bytes())
                        info["recipe_sha256"] = verilog.fingerprint(path / "task/run.py")
                    save(path, info)
                    self.assertEqual(restore(), draft())
                    other = draft(**change)
                    swapped = dict(info, job=verilog.job(other), mark=verilog.mark(other), draft=other)
                    save(path, swapped)
                    with self.assertRaisesRegex(ValueError, "changed test files"):
                        restore()
                    # The measured mark still disagrees if the job is copied too.
                    (path / "task/job.json").write_text(json.dumps(dict(swapped["job"], layout=False)))
                    with self.assertRaisesRegex(ValueError, "changed test files"):
                        restore()

    def test_an_earlier_run_without_a_mark_needs_its_original_settings(self):
        path = self.made(dict(simulation=receipt(25), gates=mapped(25)))
        restore = lambda: verilog.api("", self.home, dict(op="hdl-files", run=path.name))
        for text in ("{}", "{", None):
            (path / "result.json").unlink(missing_ok=True)
            if text is not None:
                (path / "result.json").write_text(text)
            self.assertEqual(restore(), draft())
        info = json.loads((path / "info.json").read_text())
        (path / "info.json").write_text(json.dumps(dict(info, draft=draft(mhz=25))))
        with self.assertRaisesRegex(ValueError, "changed test files"):
            restore()
        (path / "info.json").write_text(json.dumps(info))
        settings = path / "task/job.json"
        settings.write_text(json.dumps(verilog.layout_job(info["job"], True)))
        self.assertEqual(restore(), draft())
        for text in ("{", "[]", "{}"):
            settings.write_text(text)
            with self.assertRaisesRegex(ValueError, "changed test files"):
                restore()
        settings.unlink()
        with self.assertRaisesRegex(ValueError, "changed test files"):
            restore()

    def test_project_list_never_grades_an_edited_or_unreadable_draft(self):
        self.assertIsNone(verilog.standing(self.home))
        files = draft()
        self.made(dict(step="", simulation=receipt(25), gates=mapped(25),
                       synthesis=dict(area_um2=10, cells=5, flops=1, latches=[]),
                       timing=dict(slow=dict(setup=1., period=4.), typical=dict(setup=2., period=2.))))
        for change in (dict(design=files["design"] + "\n// edit"), dict(bench=files["bench"] + "\n"),
                       dict(mhz=52), dict(expected_checks=26), dict(kit="ihp-sg13g2"), dict(design="")):
            with self.subTest(change=list(change)):
                verilog.keep(self.home, dict(files, **change))
                self.assertEqual(verilog.standing(self.home), {"verdict": "changed"})
        for change in (dict(goal="Describe the same circuit"), {}):
            verilog.keep(self.home, dict(files, **change))
            self.assertEqual(verilog.standing(self.home)["verdict"], "pass")
        for invalid in ("{", "[]", '{"mhz": 50, "mhz": 51}'):
            (self.home / "draft.json").write_text(invalid)
            self.assertEqual(verilog.standing(self.home), {"verdict": "incomplete"})

    def test_virtual_io_clock_is_not_a_measured_design_frequency(self):
        files = draft(design="module dut(input a, output y);assign y=~a;endmodule",
                      bench="module tb;reg a;wire y;dut d(.a(a),.y(y));endmodule", clock="", top="dut", tb="tb")
        found = dict(step="", simulation=receipt(25), gates=mapped(25),
                     synthesis=dict(area_um2=4, cells=2, flops=0, latches=[]),
                     timing=dict(unclocked=0, generated=0, gated=0, loops=0, slow=dict(setup=3., period=2.)))
        path = self.made(found, files=files)
        item = verilog.outline(path)
        self.assertEqual((item["clock"], item["period_ns"], item["verdict"]), ("", None, "pass"))
        timing = verilog.brief(found, "pass", clocked=False)["timing"]
        self.assertEqual(timing, dict(clock_input=False, virtual_io_budget="pass"))
        import base64
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(base64.b64decode(verilog.export(self.home, path.name)))) as z:
            text = z.read("README.txt").decode()
        self.assertIn("No clock input", text)
        self.assertNotIn("Requested clock:", text)
        self.assertNotIn("Shortest period", text)

    def test_clock_suggestions_do_not_exceed_the_tested_limit(self):
        from decimal import Decimal

        self.assertEqual(verilog.clock_mhz(4.0), "250")
        for period in (2.275, 2355.5486, 3748.6127, 0.0001, 1000000, 0.5, 250, 7.792):
            with self.subTest(period=period):
                speed = Decimal(verilog.clock_mhz(period))
                self.assertLessEqual(speed * Decimal(str(period)), 1000)
                self.assertGreater(speed * Decimal(str(period)), Decimal("999.99"))
                if Decimal("0.001") <= speed <= 2000:
                    self.assertGreaterEqual(verilog.clock_period(float(speed)), period)

    def test_requested_clocks_never_round_to_a_slower_test(self):
        from decimal import Decimal

        for mhz in (*range(1, 2001), 0.001, 0.444291, 49.9376, 439.56, 999.9999999999999):
            actual = Decimal(str(verilog.clock_period(mhz)))
            requested = Decimal(1000) / Decimal(str(mhz))
            self.assertLessEqual(actual, requested)
            self.assertLess(requested - actual, Decimal("0.0001"))
        job = verilog.job(draft(mhz=600))
        self.assertEqual(job["period_ns"], 1.6666)
        info = dict(job=job, recipe_sha256=verilog.fingerprint(verilog.RECIPE / "run.py"))
        self.assertFalse(verilog.historical(info))
        self.assertTrue(verilog.historical(dict(info, job=dict(job, period_ns=1.6667))))

    def test_export_says_what_is_open(self):
        import base64
        import io
        import zipfile

        good = dict(step="", simulation=receipt(25), gates=mapped(25), timing=dict(slow=dict(setup=1.0, period=4.0)))
        path = self.made(good, layout=dict(drc_errors=0, lvs_errors=0, route_errors=0, setup_ns=-0.5, hold_ns=0.1, gates="pass", gate_result=receipt(25)))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(verilog.export(self.home, path.name)))) as z:
            said = z.read("README.txt").decode()
            self.assertLessEqual({"design.v", "tb.v", "job.json", "result.json", "run.py"}, set(z.namelist()))
        self.assertIn("still open: setup_ns", said)
        self.assertIn("250 MHz", said)
        self.assertIn("docker run --rm --pull=never --network none", said)

    def test_export_reports_a_synthesis_stop_after_passing_simulation(self):
        path = self.made(dict(step="", simulation=receipt(25), stopped=dict(step="synthesis", text="tool stopped")))
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info = json.loads((path / "info.json").read_text())
        info["recipe_sha256"] = verilog.fingerprint(recipe)
        verilog.save_info(path, info)
        (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=False)))
        said = verilog.export_files(self.home, path.name)["README.txt"].decode()
        self.assertIn("Synthesis stopped before gate testing", said)
        self.assertNotIn("Incomplete simulation record", said)

    def test_bad_testbench_count_in_the_download(self):
        found = dict(step="", simulation=dict(verdict="fail", reason="invalid_result", lines=["SILICO_RESULT PASS 4/5"]))
        path = self.made(found)
        said = verilog.export_files(self.home, path.name)["README.txt"].decode()
        self.assertIn("unequal counts (4/5)", said)
        self.assertNotIn("Shortest period", said)

    def test_history_distinguishes_a_conflicting_plan_from_a_failed_test(self):
        sim = dict(receipt(671), verdict="fail", reason="count_mismatch")
        found = dict(step="", simulation=sim)
        path = self.made(found, draft(expected_checks=672))
        # A count mismatch stops the run before the mapped gates are tested.
        found.pop("test_sha256")
        (path / "result.json").write_text(json.dumps(found))
        self.assertIsNone(verilog.outline(path)["count_difference"])
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info = json.loads((path / "info.json").read_text())
        info["recipe_sha256"] = verilog.fingerprint(recipe)
        verilog.save_info(path, info)
        (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=False)))
        line = verilog.outline(path)
        self.assertEqual(line["verdict"], "fails")
        self.assertEqual(line["count_difference"], dict(reported=671, planned=672))
        self.assertIsNone(line["testbench_checks"])
        self.assertIsNone(line["period_ns"])
        for change in (dict(checks=True), dict(lines=["SILICO_RESULT PASS 671/672"]),
                       dict(reason="testbench"), dict(protocol="other"), dict(checks=672)):
            with self.subTest(change=change):
                (path / "result.json").write_text(json.dumps(dict(found, simulation={**sim, **change})))
                self.assertIsNone(verilog.outline(path)["count_difference"])
        (path / "result.json").write_text(json.dumps(dict(found, test_mark="other")))
        self.assertIsNone(verilog.outline(path)["count_difference"])
        (path / "result.json").write_text(json.dumps(found))
        (path / "task/tb.v").write_text("changed")
        self.assertEqual(verilog.outline(path)["verdict"], "incomplete")
        self.assertIsNone(verilog.outline(path)["count_difference"])

    def test_history_and_download_explain_a_rejected_comparison(self):
        explanation = "The helper drops the high bits of data."
        gates = dict(mapped(25), verdict="fail", reason="bench_width", lines=[explanation])
        path = self.made(dict(step="", simulation=receipt(25), gates=gates))
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info = json.loads((path / "info.json").read_text())
        info["recipe_sha256"] = verilog.fingerprint(recipe)
        verilog.save_info(path, info)
        (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=False)))
        summary = verilog.outline(path)
        self.assertEqual((summary["verdict"], summary["gate_reason"]), ("gates", "bench_width"))
        said = verilog.export_files(self.home, path.name)["README.txt"].decode()
        self.assertIn("Further checks blocked layout. " + explanation, said)
        self.assertNotIn("Historical result", said)

    def test_a_model_only_proposes(self):
        verilog.keep(self.home, draft(goal="an SPI slave", design="", bench=""))
        req = dict(op="hdl-review", name="codex", draft=draft(goal="an SPI slave", design="", bench=""))
        with mock.patch.object(verilog.context, "scan"):
            review = verilog.ask("", self.home, req)
            self.assertIn("an SPI slave", review["prompt"])
            send = {**req, "op": "hdl-ask", "accounts": {"codex": "a"}}
            with self.assertRaisesRegex(ValueError, "Review the request again"):
                verilog.ask("", self.home, {**send, "token": "x"})
            with mock.patch.object(verilog.assistant, "ask", return_value=dict(design=verilog.EXAMPLE, bench=verilog.EXAMPLE_BENCH, notes="done")):
                data = verilog.ask("", self.home, {**send, "token": review["token"]})
            with mock.patch.object(verilog.assistant, "ask", return_value=dict(design="no code", notes="sorry")), self.assertRaisesRegex(ValueError, "did not return a circuit"):
                verilog.ask("", self.home, {**send, "token": review["token"]})
        self.assertEqual((data["draft"]["design"], data["proposal"]["notes"]), ("", "done"))
        self.assertIsNone(verilog.api("", self.home, dict(op="hdl-decide", proposal=data["proposal"]["id"]))["proposal"])

    def test_a_goal_that_names_wafer_space_tells_the_model_its_process(self):
        note = {"service": "wafer.space", "process": "GF180MCU", "slots": {"1x1": {"die_um": [3932, 5122]}}}
        req = dict(op="hdl-review", name="codex", draft=draft(goal="a counter for a wafer.space 1x1 slot", design="", bench=""))
        with mock.patch.object(verilog.context, "scan"), mock.patch.object(verilog.die, "named", return_value=note):
            said = verilog.ask("", self.home, req)["prompt"]
        self.assertIn('"shuttle"', said)
        self.assertIn("GF180MCU", said)
        with mock.patch.object(verilog.context, "scan"):
            self.assertNotIn('"shuttle"', verilog.ask("", self.home, {**req, "draft": draft(goal="a counter", design="", bench="")})["prompt"])

    def test_a_version_that_passed_is_checked_and_not_corrected(self):
        good = dict(step="", simulation=receipt(25), gates=mapped(25),
                    synthesis=dict(cells=5, flops=1, area_um2=33, latches=[]),
                    timing=dict(slow=dict(setup=1.0, period=4.0), typical=dict(setup=2., period=3.), unclocked=0, generated=0, gated=0, loops=0))
        path = self.made(good)
        req = dict(op="hdl-review", name="codex", draft=draft(goal="a counter"))
        info = json.loads((path / "info.json").read_text())
        with mock.patch.object(verilog.context, "scan"):
            (path / "info.json").write_text(json.dumps({**info, "mark": verilog.mark(req["draft"])}))
            older = verilog.ask("", self.home, req)["prompt"]
            self.assertIn('"historical"', older)
            self.assertNotIn('"check": true', older)
            self.assertNotIn('"period":', older)
            info.update(mark=verilog.mark(req["draft"]), recipe_sha256=verilog.fingerprint(verilog.RECIPE / "run.py"))
            verilog.save_info(path, info)
            (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=False)))
            (path / "task/run.py").write_bytes((verilog.RECIPE / "run.py").read_bytes())
            reviewed = verilog.ask("", self.home, req)["prompt"]
            self.assertIn('"check": true', reviewed)
            self.assertIn('"period": 4.0', reviewed)
            for change in ({"timing": {**good["timing"], "slow": {"setup": 0.1, "period": 1.0}}},
                           {"gates": {**good["gates"], "start": "known"}},
                           {"gates": {**good["gates"], "startup": {"0": "pass", "1": "endless"}}}):
                (path / "result.json").write_text(json.dumps({**good, **change}))
                prompt = verilog.ask("", self.home, req)["prompt"]
                self.assertIn('"verdict": "incomplete"', prompt)
                self.assertNotIn('"period":', prompt)
                self.assertNotIn('"check": true', prompt)
                self.assertEqual(verilog.outline(path)["verdict"], "incomplete")
                with self.assertRaisesRegex(ValueError, "changed test record"):
                    verilog.export_files(self.home, path.name)
            (path / "result.json").write_text(json.dumps(good))
            (path / "task/tb.v").write_text("changed")
            self.assertNotIn('"check": true', verilog.ask("", self.home, req)["prompt"])
            (path / "task/tb.v").write_text(req["draft"]["bench"])
            (path / "result.json").write_text(json.dumps({**good, "gates": dict(verdict="fail", lines=["FAIL"])}))
            self.assertNotIn('"check": true', verilog.ask("", self.home, req)["prompt"])

    def test_digital_requests_lead_here(self):
        def route(text):
            return studio.read_back(studio.design_route(None, {"bench": "", "suggested": ""}, dict(op="design-route", prompt=text)), text)

        for text in ("Design an SPI slave with four 8-bit registers", "a UART receiver at 50 MHz", "necesito un contador de 8 bits", "a FIFO with 16 words", "traffic light state machine"):
            self.assertTrue(route(text).get("verilog"), text)
        for text in ("Design a 16-bit multiplier", "a 12-bit SAR ADC with SPI", "a 10 GHz LNA", "an NMOS sweep", "a bandgap reference", "a full radar front end"):
            self.assertFalse(route(text).get("verilog"), text)

    def test_kept_in_a_project(self):
        good = dict(step="", simulation=receipt(25), gates=mapped(25),
                    timing=dict(slow=dict(setup=1.0, period=4.0)))
        with tempfile.TemporaryDirectory() as work, mock.patch.object(studio, "HOME", Path(work).resolve() / "studio"):
            self.home = studio.HOME / "verilog"
            self.made(good)
            studio.HOME.joinpath("projects").mkdir(parents=True)
            call = studio.api
            call({"op": "create", "name": "chip"})
            transfer = {"op": "hdl-keep", "to": "chip", "name": "SPI registers"}
            with self.assertRaisesRegex(ValueError, "another tab"):
                call(dict(transfer, base_version="stale"))
            for stale in (None, "old"):
                with self.assertRaisesRegex(ValueError, "project was replaced"):
                    call(dict(transfer, to_project_id=stale))
            self.assertEqual(call({"op": "state"})["catalog"]["items"][0]["count"], 0)
            identity = call({"op": "state"})["catalog"]["items"][0]["project_id"]
            copy = dict(transfer, base_version=call({"op": "hdl-read"})["draft_version"],
                        to_project_id=identity, copy_id="same-attempt-01")
            item = call(dict(copy))
            self.assertEqual(call(dict(copy))["id"], item["id"])
            self.assertEqual(call({"op": "state"})["catalog"]["items"][0]["count"], 1)
            with self.assertRaisesRegex(ValueError, "Invalid copy"):
                call(dict(copy, copy_id=[]))
            with self.assertRaisesRegex(ValueError, "another tab"):
                call(dict(copy, base_version="stale"))
            self.assertNotEqual(call(dict(copy, copy_id="new-attempt-02"))["id"], item["id"])
            self.assertEqual((item["choice"], item["group"]), ("verilog", projects.GROUPS[4]))
            data = call({"op": "hdl-read", "project": "chip", "block": item["id"]})
            self.assertEqual((data["run"]["verdict"], data["draft"]["mhz"]), ("pass", 50))
            self.assertEqual(call({"op": "project-stages", "project": "chip"})[item["id"]]["verilog"]["verdict"], "pass")

    @unittest.skipUnless(os.getenv("TEST_EDA"), "needs the design image")
    def test_reset_domains_and_truncated_comparisons_on_real_gates(self):
        cases = [
            ("independent", """
module dut(input clk,a_rst_n,b_rst_n,output reg [3:0] qa,qb);
  always @(posedge clk or negedge a_rst_n) if (!a_rst_n) qa<=0; else qa<=qa+1;
  always @(posedge clk or negedge b_rst_n) if (!b_rst_n) qb<=0; else qb<=qb+3;
endmodule""", """
  reg clk=0,ra=0,rb=0; wire [3:0] qa,qb; reg [3:0] ea=0,eb=0;
  dut u(.clk(clk),.a_rst_n(ra),.b_rst_n(rb),.qa(qa),.qb(qb)); always #5 clk=~clk;
  task look; if ({qa,qb}!=={ea,eb}) errors=errors+1; endtask
  initial begin
    repeat(2) @(negedge clk); look;
    ra=1; repeat(20) begin @(negedge clk); ea=ea+1; look; end
    ra=0; ea=0; @(negedge clk); look;
    rb=1; repeat(20) begin @(negedge clk); eb=eb+3; look; end
""", 42),
            ("select", """
module dut(input clk,cs_n,mosi,output reg [7:0] word_out);
  reg [2:0] n; reg [6:0] sh;
  always @(posedge clk or posedge cs_n) if (cs_n) n<=0; else n<=n+1;
  always @(posedge clk) if (!cs_n) begin
    sh<={sh[5:0],mosi}; if (n==7) word_out<={sh,mosi};
  end
endmodule""", """
  reg clk,cs_n,mosi; reg [7:0] word_in; wire [7:0] q; integer k;
  dut u(.clk(clk),.cs_n(cs_n),.mosi(mosi),.word_out(q));
  initial begin
    clk=0; cs_n=1; mosi=0; #20;
    for(i=0;i<40;i=i+1) begin
      word_in=i*37+11; cs_n=0; #10;
      for(k=7;k>=0;k=k-1) begin mosi=word_in[k]; #5 clk=1; #5 clk=0; end
      #5 cs_n=1; #10; if(q!==word_in) errors=errors+1;
    end
""", 40),
        ]
        small = """
module dut(input clk,rst_n,en,input [7:0] a,output reg [7:0] data);
  always @(posedge clk or negedge rst_n)
    if(!rst_n) data<=0; else if(en) data<={4'b0,a[3:0]};
endmodule"""
        narrow = """
  reg clk=0,rst_n=0,en=0; reg [7:0] a=0; wire [7:0] q;
  dut u(.clk(clk),.rst_n(rst_n),.en(en),.a(a),.data(q)); always #5 clk=~clk;
  task look(input [3:0] value,want); if(value!==want) errors=errors+1; endtask
  initial begin
    repeat(2) @(negedge clk); if(q!==8'd0) errors=errors+1;
    rst_n=1; en=1;
    for(i=0;i<20;i=i+1) begin a=i+100; @(negedge clk); look(q,a); end
    en=0; rst_n=0; @(negedge clk); RELEASE
    if(q!==8'd0) errors=errors+1;
"""
        cases.extend([("during", small, narrow.replace("RELEASE", ""), 22),
                      ("after", small, narrow.replace("RELEASE", "rst_n=1; @(negedge clk);"), 22)])
        # A combined reset survives as a gate driving the reset pin, while
        # the upper four constant bits disappear from the register bank.
        combined = small.replace("rst_n,en", "rst_n,clear,en").replace(
            " or negedge rst_n", "").replace("if(!rst_n)", "if(!rst_n || clear)")
        sliced = narrow.replace("RELEASE", "").replace("rst_n=0,en", "rst_n=0,clear=0,en").replace(
            ".en(en)", ".clear(clear),.en(en)").replace("look(q,a)", "look(q[3:0],a[3:0])")
        cases.append(("combined", combined, sliced, 22))
        # A registered reset must still suppress the final full-width check.
        # A valid signal folded into the clear must not become a reset itself.
        registered = small.replace(" or negedge rst_n", "").replace(
            "  always", "  reg z; always @(posedge clk) z<=!rst_n;\n  always").replace("if(!rst_n)", "if(z)")
        registered_bench = narrow.replace("RELEASE", "").replace(
            "rst_n=1; en=1;", "rst_n=1; en=1; repeat(2) @(negedge clk);").replace(
            "rst_n=0; @(negedge clk);", "rst_n=0; repeat(2) @(negedge clk);").replace(
            "look(q,a)", "look(q[3:0],a[3:0])")
        cases.append(("registered", registered, registered_bench, 22))
        cases.append(("mixed", combined.replace("|| clear", "|| clear || !en").replace(
            "else if(en)", "else"), sliced, 22))
        delayed = combined.replace("  always", "  reg [7:0] stage;\n  always").replace(
            "data<=", "stage<=").replace("endmodule", "  always @(posedge clk) data<=stage;\nendmodule")
        delayed_bench = sliced.replace("rst_n=0; @(negedge clk);", "rst_n=0; repeat(2) @(negedge clk);").replace(
            "i+100; @(negedge clk);", "i+100; repeat(2) @(negedge clk);")
        cases.append(("pipeline", delayed, delayed_bench, 22))
        enabled = delayed.replace("data<=stage", "if(en || !rst_n) data<=stage")
        cases.append(("enabled", enabled, delayed_bench, 22))
        summed = delayed.replace("stage;", "stage,extra;", 1).replace(
            "data<=stage;", "data<=stage+extra;\n  always @(posedge clk) if(!rst_n || clear) extra<=0; else extra<=a;")
        cases.append(("sum", summed, delayed_bench.replace("look(q[3:0],a[3:0])", "look(q[3:0],a[3:0]<<1)"), 22))
        for pin in ("presetn", "hresetn", "rst_async_n"):
            design = small.replace(" or negedge rst_n", "").replace("rst_n", pin)
            body = narrow.replace("RELEASE", "").replace("look(q,a)", "look(q[3:0],a[3:0])")
            cases.append((pin, design, body.replace("rst_n", pin), 22))
        # A one-cycle valid is already low by the time the result is sampled.
        # Synthesis may fold it into a synchronous clear on the output flops.
        cases.append(("valid", """
module dut(input clk,rst_n,iv,input [7:0] a,output reg [7:0] p,output reg ov);
  reg v1; reg [7:0] q;
  always @(posedge clk) if (!rst_n) begin v1<=0; q<=0; p<=0; ov<=0; end
  else begin v1<=iv; q<=a; ov<=v1; p<=v1?(q^8'h5a):8'd0; end
endmodule""", """
  reg clk=0,rst_n=0,iv=0; reg [7:0] a=0; wire [7:0] p; wire ov;
  dut u(.clk(clk),.rst_n(rst_n),.iv(iv),.a(a),.p(p),.ov(ov)); always #5 clk=~clk;
  initial begin
    repeat(3) @(negedge clk); if(p!==0||ov!==0) errors=errors+1; rst_n=1;
    for(i=0;i<20;i=i+1) begin
      iv=1; a=i*37+5; @(negedge clk); iv=0; @(negedge clk);
      if(ov!==1||p!==(a^8'h5a)) errors=errors+1;
      @(negedge clk); if(ov!==0) errors=errors+1;
    end
""", 41))
        cases.append(("divider", """
module dut(input clk,rst_n,input [7:0] a,output reg [7:0] p,output reg ov);
  reg [1:0] ctr;
  always @(posedge clk) if(!rst_n) begin ctr<=0; p<=0; ov<=0; end
  else begin ctr<=ctr+1; ov<=(ctr==3); p<=(ctr==3)?(a^8'h5a):8'd0; end
endmodule""", """
  reg clk=0,rst_n=0; reg [7:0] a=0; wire [7:0] p; wire ov;
  dut u(.clk(clk),.rst_n(rst_n),.a(a),.p(p),.ov(ov)); always #5 clk=~clk;
  initial begin
    repeat(3) @(negedge clk); if(p!==0||ov!==0) errors=errors+1; rst_n=1;
    for(i=0;i<80;i=i+1) begin
      a=i*37+5; @(negedge clk);
      if(ov!==(i%4==3)) errors=errors+1;
      if(ov && p!==(a^8'h5a)) errors=errors+1;
    end
""", 101))
        cases.append(("tail", """
module dut(input clk,rst_n,input [7:0] a,output reg [7:0] p,output reg ov);
  always @(posedge clk) if(!rst_n) begin p<=0; ov<=0; end
  else begin p<=a^8'h5a; ov<=1; end
endmodule""", """
  reg clk=0,rst_n=0; reg [7:0] a=0; wire [7:0] p; wire ov;
  dut u(.clk(clk),.rst_n(rst_n),.a(a),.p(p),.ov(ov)); always #5 clk=~clk;
  initial begin
    repeat(5) @(negedge clk); if(p!==0||ov!==0) errors=errors+1; rst_n=1;
    for(i=0;i<40;i=i+1) begin
      a=i*37+5; @(negedge clk);
      if(ov!==1||p!==(a^8'h5a)) errors=errors+1;
    end
    rst_n=0; repeat(4) @(negedge clk); if(p!==0||ov!==0) errors=errors+1;
    repeat(300) @(negedge clk);
""", 42))
        cases.append(("sequential", cases[0][1], """
  reg clk=0,ra=0,rb=0; wire [3:0] qa,qb; reg [3:0] ea=0,eb=0;
  dut u(.clk(clk),.a_rst_n(ra),.b_rst_n(rb),.qa(qa),.qb(qb)); always #5 clk=~clk;
  initial begin
    repeat(2) @(negedge clk);
    ra=1; repeat(16) begin @(negedge clk); ea=ea+1; if(qa!==ea) errors=errors+1; end
    ra=0; rb=1; repeat(64) begin @(negedge clk); eb=eb+3; if(qb!==eb) errors=errors+1; end
""", 80))
        for case, design, body, n in cases:
            with self.subTest(case=case):
                bench = "`timescale 1ns/1ps\nmodule tb; integer i,errors=0;\n" + body + f"""
    if(errors) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS {n}/{n}");
    $finish;
  end
endmodule"""
                home = self.home / case
                verilog.start(home, draft(top="dut", clock="clk", tb="tb", design=design, bench=bench, expected_checks=n))
                while verilog.running():
                    time.sleep(0.3)
                run = verilog.read(home)["run"]
                gates = run["result"]["gates"]
                probe = gates["output_test"]
                if case in ("independent", "select", "sequential", "valid", "divider", "tail"):
                    self.assertEqual(run["verdict"], "pass", gates)
                    domains = {"select": {}, "valid": {"rst_n": 0}, "divider": {"rst_n": 0}, "tail": {"rst_n": 0}}
                    self.assertEqual(probe["resets"], domains.get(case, {"a_rst_n": 0, "b_rst_n": 0}))
                    if case == "tail":
                        self.assertLess(probe["last_active"]["rst_n"], probe["events"] // 4)
                    if case == "sequential":
                        self.assertLess(probe["last_active"]["a_rst_n"], probe["events"] // 4)
                    if case == "select":
                        text = verilog.export_files(home, run["id"])["README.txt"].decode()
                        self.assertIn("without an identified reset. word_out[0]", text)
                else:
                    self.assertEqual(run["verdict"], "gates", gates)
                    self.assertEqual(gates["reason"], "bench_width" if case == "after" else "output_test")
                    if case in ("combined", "pipeline", "enabled"):
                        self.assertTrue(all(row["reset"].startswith("internal_reset_") for row in probe["trials"]))
                    path = home / "runs" / run["id"]
                    self.assertEqual(verilog.outline(path)["gate_reason"], gates["reason"])
                    said = verilog.export_files(home, path.name)["README.txt"].decode()
                    self.assertIn("Further checks blocked layout. " + gates["lines"][0][:1000], said)
                    missed = [row["signal"] for row in probe["trials"] if row["delayed"] == "missed"]
                    self.assertEqual(missed, [] if case == "after" else [f"data[{bit}]" for bit in range(4, 8)])

    @unittest.skipUnless(os.getenv("TEST_EDA"), "needs the design image")
    def test_the_example_end_to_end(self):
        for kit in verilog.KITS:
            home = self.home / kit
            verilog.start(home, draft(kit=kit))
            while verilog.running():
                time.sleep(0.3)
            run = verilog.read(home)["run"]
            self.assertEqual((run["state"], run["verdict"]), ("Done", "pass"), run)
            self.assertFalse(run["result"]["synthesis"]["latches"])
        # A wrong circuit has to fail, or the testbench proves nothing.
        wrong = draft(design=verilog.EXAMPLE.replace("out <= {out[6:0], 1'b0}", "out <= {out[5:0], 2'b0}"))
        verilog.start(self.home / "wrong", wrong)
        while verilog.running():
            time.sleep(0.3)
        self.assertEqual(verilog.read(self.home / "wrong")["run"]["verdict"], "fails")


if __name__ == "__main__":
    unittest.main()
