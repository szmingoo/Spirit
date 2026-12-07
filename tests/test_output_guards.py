import copy
import json
from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from webapp.agent_runner import SCHEMA, DepartmentOutputBlocked, run_department
from webapp.output_guards import OutputRejected, public_source_url, validate_output


def valid_answer():
    definitions=SCHEMA['$defs']
    return {'response':'@老板，8D 是用于质量问题整改的八步闭环方法。', 'sources':[],
            'plan':{key:'' for key in definitions['DevelopmentPlan']['properties']},
            'research':{key:'' for key in definitions['Research']['properties']}}


class GuardrailsTests(unittest.TestCase):
    def check(self, answer, **kwargs):
        return validate_output(json.dumps(answer,ensure_ascii=False),role='市场部',**kwargs)

    def test_knowledge_answer_does_not_require_web_search(self):
        output,audit=self.check(valid_answer())
        self.assertTrue(audit['passed'])
        self.assertEqual([],output['sources'])

    def test_invalid_structure_and_overlong_output_are_rejected_not_truncated(self):
        for change in ({'response':''},{'response':'x'*4001},{'response':42},{'invented_field':'x'}):
            with self.subTest(change=next(iter(change))):
                answer=valid_answer();answer.update(change)
                with self.assertRaises(OutputRejected): self.check(answer)

    def test_source_links_must_be_public_http(self):
        for url in ('javascript:alert(1)','file:///C:/secret','http://127.0.0.1/a','http://localhost:3000','http://10.0.0.1','https://user:pass@example.com','https://service.local'):
            with self.subTest(url=url):
                answer=valid_answer();answer['sources']=[{'title':'来源','url':url,'snippet':'依据'}]
                with self.assertRaises(OutputRejected): self.check(answer)
        self.assertTrue(public_source_url('https://www.miit.gov.cn/example'))

    def test_empty_promises_do_not_pass(self):
        for response in ('@老板，收到，稍后调研回复。','@老板，收到。我们会围绕你的问题补充购买信号。'):
            answer=valid_answer();answer['response']=response
            with self.assertRaises(OutputRejected): self.check(answer)

    def test_complete_market_report_needs_evidence_and_software_solution(self):
        answer=valid_answer()
        with self.assertRaises(OutputRejected): self.check(answer,require_research=True)
        answer['research']={key:'已说明' for key in answer['research']}
        answer['sources']=[{'title':'官方来源','url':'https://www.miit.gov.cn/example','snippet':'需求依据'}]
        self.assertTrue(self.check(answer,require_research=True)[1]['passed'])
        answer['research']['software_solution']=''
        with self.assertRaises(OutputRejected): self.check(answer,require_research=True)

    def test_first_rd_plan_requires_schedule_cost_and_tdd(self):
        answer=valid_answer()
        with self.assertRaises(OutputRejected): self.check(answer,require_plan=True)
        answer['plan']={key:'研发方案' for key in answer['plan']}
        self.assertTrue(self.check(answer,require_plan=True)[1]['passed'])
        answer['plan']['tdd_markdown']=''
        with self.assertRaises(OutputRejected): self.check(answer,require_plan=True)

    def test_discussion_rd_requires_cycle_and_rejects_tdd(self):
        answer=valid_answer()
        answer['response']='@老板，这个产品的研发周期是 6 周：第 1–2 周做取证，第 3–4 周做报告，第 5–6 周做试单。'
        answer['plan']['delivery_time']='6 周：第 1–2 周取证，第 3–4 周报告，第 5–6 周试单'
        with self.assertRaises(OutputRejected): self.check(answer,require_cycle=True)
        answer['response']='@老板，研发周期是 6 周：第 1–2 周取证，第 3–4 周报告，第 5–6 周试单。'
        self.assertTrue(self.check(answer,require_cycle=True)[1]['passed'])
        answer['plan']['tdd_markdown']='接口与数据表'
        with self.assertRaises(OutputRejected): self.check(answer,require_cycle=True)

    def test_one_repair_then_validated_answer_is_returned(self):
        bad=valid_answer();bad['response']='@老板，收到，稍后调研回复。'
        outputs=iter((bad,valid_answer()))
        def fake_run(command,**kwargs):
            Path(command[command.index('-o')+1]).write_text(json.dumps(next(outputs),ensure_ascii=False),encoding='utf-8')
            return CompletedProcess(command,0,'','')
        with patch('webapp.agent_runner.shutil.which',return_value='codex'),patch('webapp.agent_runner.subprocess.run',side_effect=fake_run) as model:
            answer=run_department('市场部','8D是什么')
            self.assertEqual(2,model.call_count)
            self.assertEqual(2,answer['guardrails']['attempts'])
            self.assertTrue(answer['guardrails']['passed'])
            self.assertIn('Guardrails 校验未通过',model.call_args.kwargs['input'])

    def test_invalid_output_is_never_returned_after_retry_limit(self):
        bad=valid_answer();bad['response']=''
        def fake_run(command,**kwargs):
            Path(command[command.index('-o')+1]).write_text(json.dumps(bad),encoding='utf-8')
            return CompletedProcess(command,0,'','')
        with patch('webapp.agent_runner.shutil.which',return_value='codex'),patch('webapp.agent_runner.subprocess.run',side_effect=fake_run) as model:
            with self.assertRaises(DepartmentOutputBlocked) as failure: run_department('市场部','问题')
            self.assertEqual(2,model.call_count)
            self.assertFalse(failure.exception.audit['passed'])


if __name__=='__main__': unittest.main()
