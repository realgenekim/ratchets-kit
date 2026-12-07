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

def render_config(value):
    if isinstance(value, dict):
        return '{' + ' '.join(render_config(k) + ' ' + render_config(v) for k,v in value.items()) + '}'
    if isinstance(value, (list, tuple)):
        return '[' + ' '.join(render_config(v) for v in value) + ']'
    if isinstance(value, str) and value.startswith(':'):
        return value
    return json.dumps(value)


def init_git(root):
    for args in [('init','-q'), ('add','.'), ('-c','user.name=fixture','-c','user.email=fixture@localhost','commit','-qm','base')]:
        subprocess.run(['git',*args],cwd=root,check=True,capture_output=True)


def validate_catalog(catalog, test):
    for entry in catalog[':ratchets']:
        for field in [':objective', ':ears', ':witness', ':fixture', ':since']:
            test.assertTrue(isinstance(entry.get(field), str) and entry[field].strip(), 'missing ' + field)
        test.assertNotIn('\n', entry[':objective'])
        test.assertTrue(callable(getattr(test, entry[':witness'], None)))
        test.assertTrue(entry[':witness'].startswith('test_'))
        fixture = ROOT / entry[':fixture']
        for part in ['red', 'clean', 'expected.txt']:
            test.assertTrue((fixture/part).exists(), str(fixture/part))


class Ratchets(unittest.TestCase):
    def run_driver(self, root, command='check', **env):
        return subprocess.run([PYTHON, str(DRIVER), command, '--root', str(root)], capture_output=True, text=True,
            env=dict(os.environ, CRAPPER=os.environ.get('CRAPPER', str(Path(PYTHON).with_name('crapper'))),
                     DRYER=os.environ.get('DRYER', str(Path(PYTHON).with_name('dryer'))), **env))

    def setup_tree(self, directory, fixture, twin):
        root = Path(directory)
        source = ROOT / 'test/fixtures' / fixture / twin
        shutil.copytree(source, root / 'src')
        if (source / 'resources').is_dir():
            (root / 'src/resources').rename(root / 'resources')
        (root / 'ratchets.edn').write_text('{:scope ["src"] :limit 15}')
        overlay = source / 'config.edn'
        if overlay.exists():
            config = r.read_edn((root/'ratchets.edn').read_text())
            config.update(r.read_edn(overlay.read_text()))
            # Keep fixture control data outside the declared source inventory.
            (root/'src/config.edn').unlink()
            (root/'ratchets.edn').write_text(render_config(config))
        (root / 'quality').mkdir()
        for kind, entries in [('crap', {}), ('dry', set())]:
            (root / r.baseline_path(kind)).write_text(r.render_baseline(kind, entries))
        return root

    def witness(self, fixture, message):
        for twin in ['red', 'clean']:
            with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
                root = self.setup_tree(d, fixture, twin)
                if fixture == 'catalog-meta':
                    try:
                        validate_catalog(r.read_edn((root/'src/catalog.edn').read_text()), self)
                        result = subprocess.CompletedProcess([], 0, '', '')
                    except AssertionError as error:
                        result = subprocess.CompletedProcess([], 1, '', str(error))
                else:
                    baselines = {'boundary': ('boundary.edn', '#{}'),
                                 'embedded-js-css': ('embedded-js-css.edn', '{}')}
                    env = {}
                    if fixture in baselines:
                        name, empty = baselines[fixture]
                        (root/'quality'/name).write_text(empty)
                        init_git(root)
                        env['RATCHETS_BASE_REF'] = 'HEAD'
                    result = self.run_driver(root, **env)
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
    def test_catalog(self):
        catalog=r.read_edn((ROOT/'resources/ratchets/catalog.edn').read_text())
        checkout = r.read_edn((ROOT/'ratchets.edn').read_text())
        catalog[':ratchets'] += checkout[':boundaries']
        validate_catalog(catalog, self)
        for entry in catalog[':ratchets']:
            self.assertTrue((ROOT/entry[':fixture']).is_dir())
            self.assertTrue(callable(getattr(self,entry[':witness'])))
            fixture = ROOT/entry[':fixture']
            with self.subTest(ratchet=entry[':id']):
                self.witness(fixture.name,(fixture/'expected.txt').read_text().strip())
    def test_boundary_debt_only_shrinks(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root = self.setup_tree(d, 'boundary', 'red')
            debt = root/'quality/boundary.edn'
            debt.write_text('#{"src/case.py"}')
            init_git(root)
            self.assertEqual(self.run_driver(root, RATCHETS_BASE_REF='HEAD').returncode, 0)
            self.assertIn('boundary requires', self.run_driver(root).stderr)
            (root/'src/case.py').write_text('def simple():\n    return 1\n')
            self.assertEqual(self.run_driver(root, 'update', RATCHETS_BASE_REF='HEAD').returncode, 0)
            self.assertEqual(r.owner_entries(debt.read_text()), set())
            # Commit the shrink, then an older branch target must still see the shrink at merge-base.
            subprocess.run(['git','add','.'],cwd=root,check=True)
            subprocess.run(['git','-c','user.name=fixture','-c','user.email=fixture@localhost',
                            'commit','-qm','shrink'],cwd=root,check=True)
            debt.write_text('#{"src/case.py"}')
            for command in ['check', 'update']:
                result = self.run_driver(root, command, RATCHETS_BASE_REF='HEAD')
                self.assertIn('allowlist grew relative to merge-base', result.stderr)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(r.owner_entries(debt.read_text()), {'src/case.py'})

    def test_boundary_regex_and_empty_scan(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root = self.setup_tree(d, 'boundary', 'red')
            rule = {':scope':['src/*.py'], ':pattern':{':regex':'FORB.*'}}
            self.assertEqual(r.boundary_matches(root, rule), {'src/case.py'})
            rule[':scope'] = ['absent/*.py']
            with self.assertRaisesRegex(ValueError, '0 files scanned'):
                r.boundary_matches(root, rule)

    def test_embedded_counts_only_shrink(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root = self.setup_tree(d, 'embedded-js-css', 'clean')
            debt = root/'quality/embedded-js-css.edn'
            debt.write_text('{"src/page.clj" 2}')
            init_git(root)
            source = root/'src/page.clj'
            source.write_text(source.read_text() + '\n(defn inline [] "fetch(1)")\n')
            env = {'RATCHETS_BASE_REF': 'HEAD'}
            result = self.run_driver(root, **env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = self.run_driver(root, 'update', **env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(r.read_edn(debt.read_text()), {'src/page.clj': 1})
            source.write_text(source.read_text() + '\n(defn more [] "window.ready")\n')
            self.assertIn('src/page.clj: 1 -> 2', self.run_driver(root, **env).stderr)
            debt.write_text('{"src/page.clj" 3}')
            self.assertIn('allowlist grew relative to merge-base', self.run_driver(root, **env).stderr)
            debt.write_text('{"src/page.clj" 2}')
            (root/'src/new.cljs').write_text('(ns new) (def code "function(){}")')
            self.assertIn('src/new.cljs: 0 -> 1', self.run_driver(root, 'update', **env).stderr)

    def test_embedded_reader_and_empty_scan(self):
        rule = {':scope': ['src'], ':pattern': {':embedded-js-css': {
            ':exempt-attributes': ['data-on-*', 'data-signals']}}}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'src').mkdir()
            (root/'src/code.js').write_text('window.ready')
            with self.assertRaisesRegex(ValueError, '0 files scanned'):
                r.boundary_matches(root, rule)
            (root/'src/case.cljc').write_text('''(ns case)
; "document.title"
#_"querySelector"
(def regex #"fetch[(]")
(def view [:div {:style "color: red; margin: 0; padding: 0"
                 :data-ordinary "ignore => { run(); }"}])
(def code #?(:clj "a(); b(); c()" :cljs "document.title"))
(def attrs {#?@(:cljs [:data-on-click "document.title"])
            :data-ordinary "window.title"})
''')
            self.assertEqual(r.boundary_matches(root, rule), {'src/case.cljc': 5})

    def test_floor_summary_counts(self):
        samples = [(':unittest', 'Ran 4 tests in 0.1s\nOK (skipped=2)\n', 2),
                   (':kaocha', '4 tests, 8 assertions, 0 failures.', 4),
                   (':pytest', '=== 4 passed in 0.1s ===', 4),
                   (':junit', '<testsuite tests="6" skipped="2"></testsuite>', 4)]
        for runner, text, count in samples:
            self.assertEqual(r.summary_count(text, runner), count)
            with self.assertRaises(ValueError):
                r.summary_count(text + '\n' + text, runner)
            with self.assertRaises(ValueError):
                r.summary_count('no summary', runner)
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root = self.setup_tree(d, 'test-floor', 'clean')
            (root/'runner.log').write_text('Ran 2 tests in 0.1s\nOK (skipped=1)\n')
            config = r.read_edn((root/'ratchets.edn').read_text())
            config[':test-floor'] = {':runner':':unittest', ':summary':'runner.log', ':min-tests':2}
            (root/'ratchets.edn').write_text(render_config(config))
            result = self.run_driver(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn('below floor', result.stderr)

    def test_catalog_missing_links_and_blank_exemption(self):
        catalog = r.read_edn((ROOT/'resources/ratchets/catalog.edn').read_text())
        for field in [':objective', ':witness', ':fixture']:
            entry = dict(catalog[':ratchets'][0])
            del entry[field]
            with self.assertRaises(AssertionError):
                validate_catalog({':ratchets':[entry]}, self)
        with tempfile.TemporaryDirectory(dir='/var/tmp/forge') as d:
            root = self.setup_tree(d, 'coverage', 'clean')
            config = r.read_edn((root/'ratchets.edn').read_text())
            config[':coverage'][':exemptions']['src/style.css'] = ' '
            (root/'ratchets.edn').write_text(render_config(config))
            self.assertIn('requires a reason', self.run_driver(root).stderr)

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
