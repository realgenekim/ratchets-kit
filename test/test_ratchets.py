from contextlib import redirect_stdout
from io import StringIO
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'resources/ratchets/driver/ratchet.py'
PYTHON = os.environ.get('RATCHETS_TEST_PYTHON', '/var/tmp/forge/rexaudit/venv/bin/python')
spec = importlib.util.spec_from_file_location('ratchet', DRIVER)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
TOOLS = r.read_edn((ROOT / 'resources/ratchets/tools.edn').read_text())
r.TOOLS = {k: (n, TOOLS[':'+n][':git/sha']) for k,n in [('crap','crapper'),('dry','dryer')]}
r.SCOPE = ('src',)
r.CONFIG = {}

class Ratchets(unittest.TestCase):
    def run_driver(self, root, command='check', **env):
        return subprocess.run([PYTHON, str(DRIVER), command, '--root', str(root)], capture_output=True, text=True,
            env=dict(os.environ, CRAPPER=os.environ.get('CRAPPER', str(Path(PYTHON).with_name('crapper'))),
                     DRYER=os.environ.get('DRYER', str(Path(PYTHON).with_name('dryer'))), **env))

    def setup_tree(self, directory, fixture, twin):
        root = Path(directory)
        shutil.copytree(ROOT / 'test/fixtures' / fixture / twin, root / 'src')
        (root / 'ratchets.edn').write_text('{:scope ["src"] :limit 15}')
        (root / 'quality').mkdir()
        for kind, entries in [('crap', {}), ('dry', set())]:
            (root / r.baseline_path(kind)).write_text(r.render_baseline(kind, entries))
        return root

    def witness(self, fixture, message):
        for twin in ['red', 'clean']:
            with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
                root = self.setup_tree(d, fixture, twin)
                result = self.run_driver(root)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 1 if twin=='red' else 0, output)
                if twin=='red':
                    self.assertIn(message, output)
                    print('RED witness:', message)
                if fixture=='js-iife' and twin=='red':
                    update = self.run_driver(root, 'update')
                    self.assertEqual(update.returncode, 0, update.stdout + update.stderr)
                    c = r.read_edn((root/'quality/crap-baseline.edn').read_text())[':entries']
                    self.assertEqual(c, {'javascript src/a.js::big':17})
                    pairs = r.read_edn((root/'quality/dry-baseline.edn').read_text())[':entries']
                    self.assertEqual(pairs, {('src/b.js::twinA','src/c.js::twinB')})
                    self.assertIn('5 complexity keys', output)
                    with redirect_stdout(StringIO()), patch.dict(os.environ, {"CRAPPER":os.environ.get("CRAPPER",str(Path(PYTHON).with_name("crapper"))), "DRYER":os.environ.get("DRYER",str(Path(PYTHON).with_name("dryer")))}):
                        measured, measured_pairs = r.scan(root)
                    self.assertEqual(set(measured), {'javascript src/a.js::big', 'javascript src/a.js::nestedFn',
                        'javascript src/b.js::twinA','javascript src/c.js::twinB','javascript src/d.js::plain'})
                    self.assertEqual(len(measured_pairs),1)
    def test_crap(self): self.witness('crap-grew','NEW python src/case.py::fresh')
    def test_dry(self): self.witness('dry-pair','NEW DUPLICATE')
    def test_js(self): self.witness('js-iife','NEW javascript src/a.js::big')
    def test_catalog(self):
        catalog=r.read_edn((ROOT/'resources/ratchets/catalog.edn').read_text())
        for entry in catalog[':ratchets']:
            self.assertTrue((ROOT/entry[':fixture']).is_dir())
            self.assertTrue(callable(getattr(self,entry[':witness'])))
    def test_waiver(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root=self.setup_tree(d,'crap-grew','clean')
            p=root/'quality/crap-baseline.edn'
            p.write_text(p.read_text().replace(':entries', ':waivers {"x" {}} :entries'))
            result=self.run_driver(root)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('waivers are not accepted (Gene decision 24)', result.stderr)
    def test_changes(self):
        old={'python old.py::moved':16,'python a.py::grown':16,'python gone.py::gone':16}
        growth, stale, missing=r.complexity_changes({'python new.py::moved':16,'python a.py::grown':17},old)
        self.assertEqual(list(growth),['python a.py::grown'])
        self.assertIn('python gone.py::gone',stale)
        many={f'python src/many.py::f{i}':16 for i in range(10)}
        self.assertTrue(r.mass_vanish_errors('crap',many,set(many)))
        self.assertTrue(r.allowance_increases('crap',{'python a.py::f':20},{},{'python a.py::f':17},set()))
    def test_missing_tools(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            result=subprocess.run(['clojure','-M:check'],cwd=ROOT,env=dict(os.environ,HOME=d),capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertEqual(result.stdout.strip(),'run: clojure -M:ratchets install-tools')

    def test_real_growth_and_move(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root=self.setup_tree(d,'crap-grew','red')
            baseline=root/'quality/crap-baseline.edn'
            baseline.write_text(r.render_baseline('crap',{'python src/case.py::fresh':16}))
            result=self.run_driver(root)
            self.assertIn('GREW python src/case.py::fresh: CC 16 -> 17',result.stderr)
            baseline.write_text(r.render_baseline('crap',{'python former.py::fresh':17}))
            result=self.run_driver(root)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_base_prevents_rebaseline(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root=self.setup_tree(d,'crap-grew','clean')
            def git(*args):
                return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
            git('init','-q')
            git('add','.')
            git('-c','user.name=fixture','-c','user.email=fixture@localhost','commit','-qm','base')
            base=git('rev-parse','HEAD')
            shutil.copyfile(ROOT/'test/fixtures/crap-grew/red/case.py',root/'src/case.py')
            self.assertEqual(self.run_driver(root,'update').returncode,0)
            result=self.run_driver(root,RATCHETS_BASE_REF=base)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('UNWAIVED BASELINE INCREASE NEW',result.stderr)

    def test_analyzer_error(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root=self.setup_tree(d,'crap-grew','clean')
            (root/'src/case.py').write_text('def invalid(:\n')
            result=self.run_driver(root)
            self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)

    def test_unwrap_preserves_bytes(self):
        source=(ROOT/'test/fixtures/js-iife/red/a.js').read_bytes()
        new,count,error=r.unwrap(source)
        self.assertFalse(error)
        self.assertEqual(count,2)
        self.assertEqual(len(new),len(source))
        self.assertEqual([i for i,b in enumerate(new) if b==10],[i for i,b in enumerate(source) if b==10])
        self.assertIn(b'fake',new)
        self.assertIn(b'window.after = 1',new)
        plain=(ROOT/'test/fixtures/js-iife/red/d.js').read_bytes()
        self.assertEqual(r.unwrap(plain)[0],plain)

    def test_mismatched_tools(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            digest=hashlib.sha256((ROOT/'resources/ratchets/tools.edn').read_bytes()).hexdigest()[:12]
            venv=Path(d)/'.cache/ratchets-kit'/digest
            subprocess.run(['python3','-m','venv','--without-pip',str(venv)],check=True,capture_output=True)
            site=next((venv/'lib').glob('python*/site-packages'))
            for name in ['crapper','dryer']:
                info=site/(name+'-0.1.0.dist-info');info.mkdir()
                (info/'METADATA').write_text('Name: '+name+'\nVersion: 0.1.0\n')
                (info/'direct_url.json').write_text(json.dumps({'vcs_info':{'commit_id':'wrong'}}))
                (venv/'bin'/name).write_text('placeholder')
            result=subprocess.run(['clojure','-M:check'],cwd=ROOT,env=dict(os.environ,HOME=d),capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertEqual(result.stdout.strip(),'run: clojure -M:ratchets install-tools')
