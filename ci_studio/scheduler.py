"""Optional in-process polling. Off by default, no external notifications."""
import asyncio,os
from datetime import datetime
from zoneinfo import ZoneInfo
from .db import connection,rows,now
from .dart import DartClient,DartError


async def polling_loop():
    interval=max(3600,int(os.getenv('CI_POLL_SECONDS','21600')))
    while True:
        await asyncio.sleep(interval)
        current=datetime.now(ZoneInfo('Asia/Seoul'))
        # Last finished calendar quarter, not an assumed published current quarter.
        q=(current.month-1)//3
        year=current.year
        if q==0:year-=1;q=4
        with connection() as db:
            companies=rows(db,'SELECT * FROM companies WHERE watched=1 AND demo=0 AND corp_code IS NOT NULL ORDER BY id LIMIT 20')
        for c in companies:
            with connection() as db:
                jid=db.execute('INSERT INTO jobs(started_at,operation,status) VALUES(?,?,?)',(now(),'정기 수집 / '+c['name'],'running')).lastrowid
            try:
                client=DartClient();result=await client.sync(c['id'],year,q,'CFS')
                if result.get('receipt'):await client.document(c['id'],result['receipt'],'CFS')
                from .app import monitor,RiskRun
                monitor(c['id'],RiskRun(as_of=current.date().isoformat(),year=year,quarter=q))
                status='completed';detail=result.get('status','no_data')
            except DartError as e:status='pending_or_failed';detail=str(e)
            except Exception:status='failed';detail='정기 수집 실패. 서버 설정과 데이터 검증 결과 확인 필요'
            with connection() as db:db.execute('UPDATE jobs SET status=?,finished_at=?,detail=? WHERE id=?',(status,now(),detail,jid))
