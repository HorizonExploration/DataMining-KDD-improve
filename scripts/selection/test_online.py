"""Alpha tests. No model calls, no access to benchmark answers."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import online as agent
from tools_v2.artifact_cache import atomic_json, digest_json, file_digest


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.out=self.root/'report'
        self.out.mkdir()
        self.tasks=['task_99001','task_99002']
        self.calls=[]
        fingerprints={}
        for t in self.tasks:
            folder=self.root/'data/input60'/t
            (folder/'context').mkdir(parents=True)
            atomic_json(folder/'task.json',dict(question='List product and status.'))
            fingerprints[t]=agent.ref.input_fingerprint(folder)
        self.ident=dict(inputs=fingerprints,configuration=dict(
            KDD_QUALITY_FEATURES='', KDD_DOC_BUDGET='solver', KDD_LOCAL_PERCENT='apply',
            KDD_DOC_WINDOW='off', KDD_DOC_DEMAND='off', KDD_MODEL_ROUTING='roles', KDD_DOC_PROFILE='apply',
            KDD_COLUMN_FIDELITY='off', KDD_SOURCE_RECOVERY='off',
            MODEL_REASONING_NAME='ecnu-max', MODEL_EXECUTION_NAME='ecnu-plus'))

    def test_document_budget_drift(self):
        with patch.dict(agent.os.environ, KDD_DOC_BUDGET='off', KDD_LOCAL_PERCENT='off',
                        KDD_DOC_WINDOW='apply', KDD_DOC_DEMAND='apply'):
            for stage in ('pilot','confirm','full'):
                settings = agent.document_settings(agent.environment(stage))
                self.assertEqual(settings, dict(doc_budget='off',local_percent='off',
                                                doc_window='apply',doc_demand='apply'))
        with self.assertRaisesRegex(Exception, 'document budget'):
            agent.validate_wave(self.wave(1,self.tasks),self.tasks,99,doc_options=settings)

    def test_manifest_alone_cannot_prove_reservation(self):
        d = self.wave(1,self.tasks)
        path = d/'temp/logs/token_summary.json'
        data = agent.read(path)
        del data['total']['stage_budget']['solver_floor']
        atomic_json(path,data)
        with self.assertRaisesRegex(Exception, 'solver reservation missing'):
            agent.validate_wave(d,self.tasks,99)

    def wave(self,n,tasks):
        self.calls.append(tasks)
        d=self.root/'runs'/f'wave{n}'
        logs=d/'temp/logs'
        logs.mkdir(parents=True)
        (d/'exit-code.txt').write_text('0\n')
        identity=digest_json(self.ident)
        atomic_json(d/'run_manifest.json',dict(identity=self.ident,identity_sha256=identity,tasks=tasks))
        atomic_json(d/'resume.json',dict(source_run=None,reused_tasks=[],pending_tasks=tasks))
        for t in tasks:
            folder=d/'predictions'/t
            folder.mkdir(parents=True)
            p=folder/'prediction.csv'
            values=['a,x\n','b,y\nc,z\n','b,y\nd,w\n']
            p.write_text('item,status\n'+values[0 if t=='task_99001' else n-1])
            atomic_json(folder/'completion.json',dict(success=True,run_identity=identity,
                                                       prediction_sha256=file_digest(p)))
        total=dict(total_http_attempts=len(tasks),solver_http_attempts=len(tasks),auxiliary_requests=0,
                   total_tokens=18,token_scope='test',http_retries=0,stop_reasons={},
                   stage_budget=dict(exhausted=False,max_requests=99,solver_floor=14))
        atomic_json(logs/'token_summary.json',dict(total=total,
                    per_task=[dict(success=True,task_id=t) for t in tasks]))
        event=dict(status=200,host='chat.ecnu.edu.cn',stage='solver',
                   requested_model='ecnu-max',response_model='ecnu-max')
        (logs/'model_requests.jsonl').write_text((json.dumps(event)+'\n')*len(tasks))
        return d

    def test_stages_pin_alpha_roles_despite_stale_environment(self):
        stale = dict(KDD_MODEL_ROUTING='task', MODEL_REASONING_NAME='ecnu-plus',
                     MODEL_EXECUTION_NAME='ecnu-max')
        with patch.dict(agent.os.environ, stale):
            for stage in ('pilot', 'confirm', 'full'):
                env = agent.environment(stage)
                self.assertEqual(env['KDD_MODEL_ROUTING'], 'roles')
                self.assertEqual(env['MODEL_REASONING_NAME'], 'ecnu-max')
                self.assertEqual(env['MODEL_EXECUTION_NAME'], 'ecnu-plus')

    def test_profile_is_fixed_across_waves(self):
        for mode in ('apply', 'audit', 'off'):
            with patch.dict(agent.os.environ, KDD_DOC_PROFILE=mode):
                for stage in agent.LIMITS:
                    env = agent.environment(stage)
                    self.assertEqual(env['KDD_DOC_PROFILE'], mode)
                    self.assertEqual(env['KDD_SOURCE_RECOVERY'], 'off')
                    self.assertEqual(env['KDD_COLUMN_FIDELITY'], 'off')
        d = self.wave(1, self.tasks)
        with self.assertRaisesRegex(ValueError, 'document quality'):
            agent.validate_wave(d, self.tasks, 99, doc_profile='audit')
        self.ident['configuration']['KDD_DOC_PROFILE'] = 'audit'
        agent.validate_wave(self.wave(2, self.tasks), self.tasks, 99, doc_profile='audit')

    @patch('online.subprocess.run')
    def test_preflight_requires_both_role_assignments(self, call):
        report = dict(admission_status='PASS', capability_status='PASS', total_requests_attempted=4,
                      api_url=agent.URL, model_routing='roles', text_model='ecnu-plus', video_model='ecnu-max',
                      reasoning_model='ecnu-max', execution_model='ecnu-plus')
        call.return_value.returncode = 0
        call.return_value.stdout = json.dumps(report)
        agent.preflight(self.out, {})
        for change in (dict(model_routing='task'), dict(reasoning_model='ecnu-plus'),
                       dict(execution_model='ecnu-max'), dict(text_model='ecnu-max')):
            call.return_value.stdout = json.dumps({**report, **change})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'preflight blocked'):
                agent.preflight(self.out, {})

    def test_manifest_must_match_roles_even_on_first_wave(self):
        for n, (key, bad) in enumerate([('KDD_MODEL_ROUTING', 'task'), ('MODEL_REASONING_NAME', 'ecnu-plus'),
                                        ('MODEL_EXECUTION_NAME', 'ecnu-max')], 1):
            with patch.dict(self.ident['configuration'], {key: bad}):
                d = self.wave(n, self.tasks)
                with self.assertRaisesRegex(ValueError, 'role'):
                    agent.validate_wave(d, self.tasks, 99)

    def test_role_audit_allows_mixed_stages_and_rejects_swaps(self):
        path = self.root / 'events'
        for stage in ('solver', 'video_result', 'doc_relevance', 'table_relevance', 'doc_prepare', 'video_preprocess'):
            for model in ('ecnu-plus', 'ecnu-max'):
                event = dict(stage=stage, requested_model=model, response_model=model,
                             status=200, host='chat.ecnu.edu.cn')
                path.write_text(json.dumps(event) + '\n')
                with self.subTest(stage=stage, model=model):
                    if stage == 'video_preprocess' or (
                            (stage in ('solver', 'video_result')) == (model == 'ecnu-max')):
                        agent.inspect_requests(path, final=True)
                    else:
                        with self.assertRaisesRegex(ValueError, 'role'):
                            agent.inspect_requests(path, final=True)

    def test_one_disagreement(self):
        result=agent.solve(self.out,self.tasks,self.wave,99,root=self.root)
        self.assertEqual(self.calls,[self.tasks,self.tasks,['task_99002']])
        self.assertEqual(result['decisions']['task_99002'],
                         dict(single='wave1',plurality='wave1',joint='wave2'))
        self.assertEqual(result['hashes']['joint']['task_99001'],result['hashes']['single']['task_99001'])
        self.assertNotEqual(result['hashes']['joint']['task_99002'],result['hashes']['single']['task_99002'])

    def test_real_dual_scorers_and_freeze(self):
        import evaluate_run
        from functools import partial
        self.out=self.root/'runs/alpha-pilot-test'
        self.out.mkdir(parents=True)
        plan={'version':agent.VERSION,'stage':'pilot','tasks':self.tasks,'parent':None,'code':{},'inputs':{},
              'preview':{'doc_profile':'apply', **agent.document_settings({})}}
        atomic_json(self.out/'plan.json',plan)
        agent.solve(self.out,self.tasks,self.wave,99,root=self.root)
        bench=self.root/'bench'
        (bench/'evaluation/configs').mkdir(parents=True)
        atomic_json(self.root/'data/public_reference_tasks.json',{'task_ids':self.tasks})
        for t in self.tasks:
            (bench/'output'/t).mkdir(parents=True)
            body='a,x\n' if t=='task_99001' else 'b,y\nc,z\n'
            (bench/'output'/t/'gold.csv').write_text('item,status\n'+body)
            atomic_json(bench/'evaluation/configs'/f'{t}.json',dict(
                schema_version='1.0',task_id=t,order_sensitive=False,
                columns=[dict(gold_index=i,gold_name=name,type='text')
                         for i,name in enumerate(['item','status'])]))
        # Real scorer code and isolated synthetic benchmark root.
        real=evaluate_run.evaluate_run_dir
        (self.root/'champion/src/data_agent_baseline').mkdir(parents=True)
        (self.root/'DataSpace/evaluation').mkdir(parents=True)
        for rel in ['champion/src/data_agent_baseline/run_compare_to_gt.py','DataSpace/evaluation/evaluate.py']:
            (self.root/rel).symlink_to(agent.ROOT/rel)
        with patch.object(agent,'ROOT',self.root), patch.object(agent,'PILOT',self.tasks), \
                patch.object(evaluate_run,'evaluate_run_dir',partial(real,root=self.root,bench_dir=bench)):
            agent.score(self.out,'pilot')
            report=agent.read(self.out/'report.json')
            self.assertEqual(report['summary']['joint']['passed'],2)
            self.assertEqual(report['summary']['plurality']['passed'],1)
            self.assertTrue(report['passed'])
            agent.prior('confirm',self.out,{}, {})
            with self.assertRaisesRegex(ValueError, 'document profile drift'):
                agent.prior('confirm',self.out,{}, {},doc_profile='off')
            atomic_json(self.out/'joint/evaluation.json',{})
            with self.assertRaisesRegex(ValueError,'evaluation changed'):
                agent.prior('confirm',self.out,{}, {})

    def test_no_third(self):
        agent.solve(self.out,['task_99001'],self.wave,99,root=self.root)
        self.assertEqual(len(self.calls),2)

    def test_reuse(self):
        d=self.wave(1,self.tasks)
        atomic_json(d/'resume.json',dict(source_run='abc',reused_tasks=self.tasks,pending_tasks=[]))
        with self.assertRaisesRegex(ValueError,'coverage'):
            agent.validate_wave(d,self.tasks,99)

    def test_mismatch(self):
        d=self.wave(1,self.tasks)
        with self.assertRaisesRegex(ValueError,'budget'):
            agent.validate_wave(d,self.tasks,98)
        with self.assertRaisesRegex(ValueError,'coverage'):
            agent.validate_wave(d,self.tasks[::-1],99)

    def test_drift(self):
        def altered(n,tasks):
            self.ident['revision']=n
            return self.wave(n,tasks)
        with self.assertRaisesRegex(ValueError,'drift'):
            agent.solve(self.out,self.tasks,altered,99,root=self.root)
        self.assertFalse((self.out/'freeze.json').exists())

    def test_reject_missing_task(self):
        def missing(n,tasks):
            d=self.wave(n,tasks)
            (d/'predictions/task_99001/completion.json').rename(d/'incomplete')
            return d
        with self.assertRaisesRegex(ValueError,'missing candidate'):
            agent.solve(self.out,self.tasks,missing,99,root=self.root)

    def test_stop(self):
        p=self.root/'events'
        for status,model,n in [(401,'',1),(503,'',5),(200,'wrong',1),(200,'',1)]:
            event=dict(status=status,host='chat.ecnu.edu.cn',requested_model='ecnu-max',response_model=model)
            p.write_text((json.dumps(event)+'\n')*n)
            with self.assertRaises(ValueError):
                agent.inspect_requests(p)

    def test_gate(self):
        x={m:{'a':[0,0]} for m in agent.ARMS}
        src=[dict(tasks=['a'],usage=dict(total_http_attempts=9))]*2
        self.assertFalse(all(agent.decision('pilot',x,src).values()))
        x['joint']['a']=[1,1]
        self.assertTrue(all(agent.decision('pilot',x,src).values()))
        x['plurality']['a']=[1,1]
        self.assertFalse(all(agent.decision('pilot',x,src).values()))
        with self.assertRaises(ValueError):
            agent.prior('full',None,{})

    @patch('online.subprocess.run')
    def test_preflight_block(self,call):
        call.return_value.returncode=1
        call.return_value.stdout=json.dumps(dict(admission_status='FAIL',total_requests_attempted=1))
        with self.assertRaises(ValueError):
            agent.preflight(self.out,{})


if __name__=='__main__':
    unittest.main()
