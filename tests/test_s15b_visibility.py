"""Offline only. Run in tests/ of a fresh verified copy. Three cases."""
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import pytest
from fastapi.testclient import TestClient
import api.main as api
from api.revision_store import RevisionStoreError
import test_s1_5b_fact_lock as base
import test_s1_5a_evaluation_entry_consistency as entry
import test_formal_revision as t
from test_formal_evaluation_skill import MockSemanticJudge, MockContentJudge

@pytest.mark.parametrize('pause,fail', [('audit',False), ('record',False), ('record',True)])
def test_pending_revision_invisible(monkeypatch,pause,fail):
    env=t.build_replay_env()
    p=env['initial_lock']
    before=p.to_snapshot()
    old_claims=len(env['claims'])
    old_audit=deepcopy(env['audits'].get(env['evaluation_id']))
    gen=t.SequenceGenerator([t._payload(t.VALID_REVISED_CONTENT,t.VALID_REVISED_EVIDENCE_MAP)])
    entry._bind(monkeypatch,env,generator=gen,judge_provider=lambda:(
        MockSemanticJudge(callback=entry._all_supported),MockContentJudge()))
    ready,release=Event(),Event()
    rolling,finish=Event(),Event()
    info={}
    register=env['fact_locks'].register_write
    def during_undo():
        rolling.set()
        if not finish.wait(30): raise RuntimeError('undo timeout')
    def track(value,undo):
        register(value,undo)
        if fail: undo.append(during_undo)
    monkeypatch.setattr(env['fact_locks'],'register_write',track)
    orig_a=env['audits'].put_new_tracked
    orig_r=env['revisions'].put_new_atomic
    def hold():
        ready.set()
        if not release.wait(30): raise RuntimeError('reader timeout')
    def audit(eid,fields,*a,**kw):
        info['eid']=eid
        info['vid']=fields['part1']['content_version_id']
        if pause=='audit':hold()
        return orig_a(eid,fields,*a,**kw)
    def record(rid,data,*a,**kw):
        if pause=='record' and 'new_evaluation_id' in data:
            info['rid']=rid
            info['inserted']=env['fact_locks'].get(info['vid'],info['eid']) is not None
            hold()
            if fail:
                info['injected']=True
                raise RevisionStoreError('simulated final record write failure')
        return orig_r(rid,data,*a,**kw)
    monkeypatch.setattr(env['audits'],'put_new_tracked',audit)
    monkeypatch.setattr(env['revisions'],'put_new_atomic',record)
    with TestClient(api.app) as writer,TestClient(api.app) as reader,ThreadPoolExecutor(2) as pool:
        fut=pool.submit(writer.post,'/api/revisions/run',json=base._revision_body(env))
        try:
            assert ready.wait(20),info
            eid,vid=info['eid'],info['vid']
            assert env['results'].get(eid) is not None
            if pause=='record':assert info['inserted']
            def read():
                return [reader.get(url).status_code for url in [
                    f'/api/evaluations/{eid}',f'/api/fact-locks/{vid}/{eid}',
                    '/api/fact-locks/%s/%s'%p.key]]
            during=pool.submit(read).result(timeout=8)
            release.set()
            if fail:
                assert rolling.wait(15),info
                assert env['fact_locks'].get(vid,eid) is not None
                info['undo_reads']=pool.submit(read).result(timeout=8)
        finally:
            release.set()
            finish.set()
        response=fut.result(timeout=20)
        after=read()
        print('visibility',pause,fail,during,after,response.status_code,info)
        assert env['fact_locks'].get(*p.key).to_snapshot()==before
        assert env['audits'].get(env['evaluation_id'])==old_audit
        if fail:
            assert info.get('injected') and response.status_code==500
            assert response.json()['detail']['code']=='REVISION_RECORD_FAILED'
            assert after==[404,404,200]
            assert info['undo_reads']==[404,404,200], info
            assert len(env['versions'].get_history(env['task_id']))==2 and len(env['claims'])==old_claims
            assert len(env['results'])==len(env['audits'])==len(env['fact_locks'])==1
            assert env['revisions'].get(info['rid'])['status']=='REVISION_FAILED'
        else:
            assert response.status_code==200,response.text
            assert after==[200,200,200]
            assert response.json()['data']['new_evaluation_id']==eid
        assert eid not in getattr(api,'_pending_revision_evaluations',set())
        assert during==[404,404,200],(pause,fail,during,after)
