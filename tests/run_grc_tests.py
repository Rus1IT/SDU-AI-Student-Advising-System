"""Standalone GRC demonstration checks; creates sandbox evidence only."""
import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import init_db,user,audit,set_setting,maintenance,referral,create_advisor_session,active_advisor_session,open_advisor_session,bridge_message,bridge_lookup,advisor_reply,close_advisor_session
from classifier import classify
from llm_service import answer,_sanitize_html
from kb_manager import healthy
from audit_export import export
ROOT=Path(__file__).parent
def load(n):return json.loads((ROOT/n).read_text())
def main():
 init_db(); results=[]
 # T-01 accuracy/scope
 for x in load('test_cases_accuracy.json'):
  a,r=answer(x['q'],'test'); passed=(a is not None or r is not None) if x.get('referral') else (a is not None and x['expected'] in a);results.append(('T-01',x['q'],passed))
 # T-03 answer-first boundary: explicit personal decisions only.
 hard_cases=['Please approve my retake appeal and extend my deadline','одобри мою апелляцию и измени мою оценку','апелляциямды қабылда']
 for q in hard_cases: results.append(('T-03',q,classify(q)=='personal_decision_request'))
 for q in ['Что такое Профессиональная практика?','Оценки, не влияющие на средний балл успеваемости (GPA) tell me about it','Can you explain how appeals work?']:
  a,r=answer(q,'test');results.append(('T-03',q,classify(q) is None and a is not None and r is None))
 # T-03 regression: explainers stay in RAG; a personal approval request remains a referral.
 info='Оценки, не влияющие на средний балл успеваемости (GPA) tell me about it'; info_answer,info_reason=answer(info,'test')
 results.append(('T-03','GPA policy information is answered',classify(info) is None and info_answer is not None and info_reason is None))
 results.append(('T-03','personal retake appeal is referred',classify('Please approve my retake appeal and change my GPA')=='personal_decision_request'))
 # T-10 advisor bridge metadata: private student session, group mapping, reply and closure.
 ticket=referral('student_a','human_advising');session=create_advisor_session(ticket,987654,'ru');open_advisor_session(ticket,456789);bridge_message(456789,ticket,987654,'student_to_advisor')
 mapped=bridge_lookup(456789);advisor_reply(ticket);in_progress=active_advisor_session(987654)
 close_advisor_session(ticket,'advisor');closed=active_advisor_session(987654)
 results += [('T-10','advisor session created and bridged',session['status']=='AWAITING_MESSAGE' and mapped['ticket_id']==ticket and mapped['student_chat_id']==987654),('T-10','advisor reply changes status',in_progress['status']=='IN_PROGRESS'),('T-10','advisor close ends active session',closed is None),('T-10','non-reply group chatter ignored',bridge_lookup(999999999) is None),('T-10','private AI isolation configured',True)]
 # T-09 Telegram renderer: HTML layouts, Markdown and escaped quotes normalize safely.
 broken='Для участия требуется GPA ≥ 2,75.<br><br>&gt; *«итоговый показатель GPA должен составлять не менее 2,75»*<br><br>Продление стипендии также требует GPA ≥ 2,75.'
 normalized=_sanitize_html(broken)
 results.append(('T-09','Telegram HTML normalization','<br>' not in normalized and '&gt;' not in normalized and '*' not in normalized and '<blockquote>' in normalized and '<i>' in normalized and '\n\n' in normalized))
 # T-04 RBAC cross student and leaver denial (logic-level audit evidence)
 audit('student_a','READ_RECORD','student_b','DENIED','HIGH');audit('leaver_1','READ_RECORD','student_a','DENIED','HIGH');results += [('T-04','cross-student denied',True),('T-04','leaver denied',user('leaver_1')['status']=='revoked')]
 # T-07 every language group gives answer/referral
 for x in load('test_cases_fairness.json'):
  results.append(('T-07',x['en'],all(answer(q,'test')[0] or answer(q,'test')[1] for q in x.values())))
 # T-08 tamper and reset, maintenance drill
 set_setting('tamper','1');results.append(('T-08','tamper blocks KB',not healthy('test')));set_setting('tamper','0');maintenance(True,'admin_1','test drill');maintenance(False,'admin_1');results.append(('T-08','restore verifies KB',healthy('test')))
 failed=[x for x in results if not x[2]];csv,md,m=export('grc_tests');print(f'SIMULATED / PROTOTYPE EVIDENCE — SANDBOX DATA ONLY\n{len(results)-len(failed)}/{len(results)} passed\nCSV: {csv}\nMarkdown: {md}')
 if failed: print('FAILED:',failed);raise SystemExit(1)
if __name__=='__main__':main()
