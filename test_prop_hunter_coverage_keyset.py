"""Offline coverage keyset tests. No Supabase connection or network."""
import os
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, Mock

import prop_hunter_coverage_watchdog as w
import prop_hunter_shared_utils as shared

NOW = datetime(2026,12,27,3,0,tzinfo=timezone.utc)
LOW = NOW - timedelta(hours=36)

def row(i, stamp):
    return {"snapshot_id":f"{i:032x}","created_at":stamp.isoformat(),
            "sport":"NBA","league":"NBA","source":"fixture","bookmaker":"fixture",
            "market":"points","market_key":"points"}

class Query:
    def __init__(self, client):
        self.client=client
        self.bounds={}
        self.orders=[]
        self.cursor=None
    def select(self, columns):
        assert columns == w.COLUMNS
        return self
    def gte(self,col,value):
        self.bounds["gte"]=(col,value)
        return self
    def lte(self,col,value):
        self.bounds["cursor_lte" if "lte" in self.bounds else "lte"]=(col,value)
        return self
    def order(self,col,desc=False):
        self.orders.append((col,desc))
        return self
    def or_(self,value):
        match=re.fullmatch(r"created_at\.lt\.([^,]+),and\(created_at\.eq\.([^,]+),snapshot_id\.gt\.([a-f0-9]{32})\)",value)
        assert match and match[1]==match[2], value
        self.cursor=(datetime.fromisoformat(match[1]),match[3])
        return self
    def limit(self,size):
        self.size=size
        return self
    def execute(self):
        c=self.client
        c.calls.append((self.bounds.copy(),self.orders.copy(),self.cursor,self.size))
        if c.error_at and len(c.calls)==c.error_at: raise RuntimeError("57014")
        if c.pages is not None:
            return type("Response",(),{"data":c.pages[len(c.calls)-1]})()
        rows=[]
        for r in c.rows:
            stamp=datetime.fromisoformat(r["created_at"])
            if not LOW<=stamp<=NOW:continue
            if self.cursor and not (stamp<self.cursor[0] or (stamp==self.cursor[0] and r["snapshot_id"]>self.cursor[1])):
                continue
            rows.append(r)
        rows.sort(key=lambda r:r["snapshot_id"])
        rows.sort(key=lambda r:datetime.fromisoformat(r["created_at"]),reverse=True)
        return type("Response",(),{"data":rows[:self.size]})()

class Client:
    def __init__(self,rows=(),*,pages=None,error_at=None):
        self.rows=list(rows);self.calls=[];self.pages=pages;self.error_at=error_at
    def table(self,name):
        assert name==w.TABLE
        return Query(self)

def meter(query, table, columns, limit):
    assert table==w.TABLE and columns==w.COLUMNS and 1<=limit<=1000
    return query.execute().data

class Tests(unittest.TestCase):
    def read(self,c):
        with patch.object(w,"table_supabase_client",return_value=c), patch.object(w,"execute_budgeted_read",side_effect=meter):
            return w.read_recent(LOW,NOW)
    def test_tied_timestamp_and_bounds(self):
        data=[row(i,NOW-timedelta(hours=1)) for i in range(1001)]
        data+=[row(i,NOW-timedelta(hours=2)) for i in range(1001,1401)]
        data.extend([row(99991,NOW+timedelta(seconds=1)),row(99992,LOW-timedelta(seconds=1))])
        c=Client(reversed(data))
        got,capped=self.read(c)
        self.assertFalse(capped)
        self.assertEqual(len(got),1401)
        self.assertEqual([r["snapshot_id"] for r in got],[r["snapshot_id"] for r in data[:1401]])
        self.assertEqual(len(c.calls),3)  # two pages plus the limit(1) end probe
        for idx,(bounds,orders,_,size) in enumerate(c.calls):
            expected={"gte":("created_at",LOW.isoformat()),"lte":("created_at",NOW.isoformat())}
            if idx==1: expected["cursor_lte"]=("created_at",(NOW-timedelta(hours=1)).isoformat())
            if idx==2: expected["cursor_lte"]=("created_at",(NOW-timedelta(hours=2)).isoformat())
            self.assertEqual(bounds,expected)
            self.assertEqual(orders,[("created_at",True),("snapshot_id",False)])
            self.assertEqual(size,1 if idx==2 else 1000)
        self.assertEqual(c.calls[1][2],(NOW-timedelta(hours=1),f"{999:032x}"))
        self.assertEqual(c.calls[2][2],(NOW-timedelta(hours=2),f"{1400:032x}"))
    def test_large_tie_group_cursor_ceiling_preserves_microseconds(self):
        stamp=NOW-timedelta(hours=1,microseconds=123456)
        data=[row(i,stamp) for i in range(2501)]
        c=Client(reversed(data))
        got,capped=self.read(c)
        self.assertFalse(capped)
        self.assertEqual(got,data)
        self.assertEqual(len(c.calls),4)  # 1000 + 1000 + 501 + empty probe
        self.assertEqual(c.calls[3][3],1)
        self.assertEqual(c.calls[3][2],(stamp,f"{2500:032x}"))
        for i in (1,2):
            bounds,_,cursor,_=c.calls[i]
            self.assertEqual(bounds["cursor_lte"],("created_at",stamp.isoformat()))
            self.assertEqual(cursor,(stamp,f"{1000*i-1:032x}"))
    def test_real_supabase_sdk_serializes_exact_keyset_url(self):
        try:
            import httpx
            from supabase import create_client
        except ImportError:
            if os.getenv("CI"):
                raise  # the CI workflow explicitly installs the dependency
            self.skipTest("Supabase SDK unavailable locally; Egress QA installs it")
        stamp=NOW-timedelta(hours=1,microseconds=123456)
        data=[row(i,stamp) for i in range(2501)]
        requests=[]
        def send(_client,request,*args,**kwargs):
            i=len(requests)
            requests.append(request)
            # Never open a socket. Construct authentic SDK HTTP responses.
            self.assertEqual(request.url.host,"coverage-watchdog-test.invalid")
            return httpx.Response(200,json=data[i*1000:(i+1)*1000],request=request)
        with patch.object(httpx.Client,"send",autospec=True,side_effect=send), patch.object(httpx.AsyncClient,"send",side_effect=AssertionError("unexpected async transport")):
            client=create_client("https://coverage-watchdog-test.invalid",
                                 "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.c3ludGhldGlj")
            with patch.object(w,"table_supabase_client",return_value=client), patch.object(shared,"_check_quota"), patch.object(shared,"_reserve_read"), patch.object(shared,"_measure_read"), patch.object(shared,"_raise_on_quota"):
                got,capped=w.read_recent(LOW,NOW)
        self.assertEqual(got,data)
        self.assertFalse(capped)
        self.assertEqual(len(requests),4)  # three pages and one limit(1) probe
        for idx,request in enumerate(requests):
            params=request.url.params
            self.assertEqual(params.get("select"),w.COLUMNS)
            self.assertEqual(params.get("order"),"created_at.desc,snapshot_id.asc")
            self.assertEqual(params.get("limit"),"1" if idx==3 else "1000")
            self.assertNotIn("offset",params)
            self.assertNotIn("count",params)
            self.assertNotIn("count=",request.headers.get("prefer",""))
            self.assertIn("%2B",str(request.url).upper()) # encoded +00:00
            expected=["gte."+LOW.isoformat(),"lte."+NOW.isoformat()]
            if idx:
                expected.append("lte."+stamp.isoformat())
                sid=f"{2500 if idx==3 else 1000*idx-1:032x}"
                self.assertEqual(params.get("or"),f"(created_at.lt.{stamp.isoformat()},and(created_at.eq.{stamp.isoformat()},snapshot_id.gt.{sid}))")
            else:
                self.assertNotIn("or",params)
            self.assertEqual(params.get_list("created_at"),expected)
    def test_exact_cap_no_sixteenth_request(self):
        c=Client([row(i,NOW) for i in range(15001)])
        got,capped=self.read(c)
        self.assertTrue(capped)
        self.assertEqual(len(got),15000)
        self.assertEqual(len(c.calls),15)
        self.assertEqual(len({r["snapshot_id"] for r in got}),15000)
    def test_short_final_and_empty(self):
        for n in (0,1000,14999):
            c=Client([row(i,NOW) for i in range(n)])
            got,capped=self.read(c)
            self.assertEqual(len(got),n)
            # 14999 ends on the 15th request: no budget left for the end probe -> explicitly capped.
            self.assertEqual(capped,n==14999)
            self.assertEqual(len(c.calls),n//1000+1)
            self.assertLessEqual(len(c.calls),15)
    def test_lower_server_cap_probe_is_positive_and_aborts(self):
        data=[row(i,NOW-timedelta(minutes=1)) for i in range(3000)]
        class Capped(Client):
            def table(inner,name):
                q=Query(inner)
                real=q.execute
                def execute():
                    result=real()
                    if q.size>1:
                        result.data=result.data[:500]   # server max-rows 500 < requested 1000
                    return result
                q.execute=execute
                return q
        c=Capped(data)
        with self.assertRaisesRegex(ValueError,"server page cap"):
            self.read(c)
        self.assertEqual([call[3] for call in c.calls],[1000,1])

    def test_real_sdk_lower_cap_negative(self):
        try:
            import httpx
            from supabase import create_client
        except ImportError:
            if os.getenv("CI"): raise
            self.skipTest("Supabase SDK unavailable locally; Egress QA installs it")
        stamp=NOW-timedelta(hours=1,microseconds=500)
        data=[row(i,stamp) for i in range(3000)]
        requests=[]
        def send(_client,request,*args,**kwargs):
            requests.append(request)
            self.assertEqual(request.url.host,"coverage-watchdog-test.invalid")
            body=data[:500] if len(requests)==1 else data[500:501]  # capped page, then a positive probe
            return httpx.Response(200,json=body,request=request)
        with patch.object(httpx.Client,"send",autospec=True,side_effect=send), patch.object(httpx.AsyncClient,"send",side_effect=AssertionError("unexpected async transport")):
            client=create_client("https://coverage-watchdog-test.invalid",
                                 "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.c3ludGhldGlj")
            with patch.object(w,"table_supabase_client",return_value=client), patch.object(shared,"_check_quota"), patch.object(shared,"_reserve_read"), patch.object(shared,"_measure_read"):
                with self.assertRaisesRegex(ValueError,"server page cap"):
                    w.read_recent(LOW,NOW)
        self.assertEqual([r.url.params.get("limit") for r in requests],["1000","1"])
        self.assertEqual(requests[1].url.params.get_list("created_at")[-1],"lte."+stamp.isoformat())

    def test_budget_edge_and_probe_never_exceed_15_requests_or_read_past_cap(self):
        # exactly 15 full pages: capped, no probe, nothing read beyond the cap
        c=Client([row(i,NOW) for i in range(15000)])
        got,capped=self.read(c)
        self.assertEqual((len(got),capped,len(c.calls)),(15000,True,15))
        # short 14th page: the probe is the 15th request and stays empty -> complete
        c=Client([row(i,NOW) for i in range(13500)])
        got,capped=self.read(c)
        self.assertEqual((len(got),capped,len(c.calls)),(13500,False,15))
        self.assertEqual(c.calls[-1][3],1)
        # short 15th page: explicit capped, still 15 requests
        c=Client([row(i,NOW) for i in range(14500)])
        got,capped=self.read(c)
        self.assertEqual((len(got),capped,len(c.calls)),(14500,True,15))

    def test_probe_row_is_never_added_to_the_result(self):
        pages=[[row(i,NOW) for i in range(999)],[row(999,NOW)]]
        with self.assertRaisesRegex(ValueError,"server page cap"):
            self.read(Client(pages=pages))

    def test_nonadvancing_malformed_or_outside_fails(self):
        base=[row(i,NOW) for i in range(1000)]
        badrows=[base[-1], dict(row(1000,NOW),snapshot_id="null"), row(1000,NOW+timedelta(seconds=1)),
                 dict(row(1000,NOW),created_at="2026-12-27T03:00:00"),
                 dict(row(1000,NOW),created_at="2026-12-27T03:00:00.1234567+00:00")]
        for bad in badrows:
            with self.subTest(bad=bad):
                c=Client(pages=[base,[bad]])
                with self.assertRaises(ValueError): self.read(c)
                self.assertEqual(len(c.calls),2)
    def test_invalid_cursor_never_enters_next_query(self):
        rows=[row(i,NOW) for i in range(999)]
        rows.append(dict(row(999,NOW),snapshot_id="not,a)cursor"))
        c=Client(pages=[rows])
        with self.assertRaises(ValueError): self.read(c)
        self.assertEqual(len(c.calls),1)
    def test_real_budgeted_reader_refuses_oversized_page_and_budget(self):
        c=Client(pages=[[row(i,NOW) for i in range(1001)]])
        with patch.object(w,"table_supabase_client",return_value=c), patch.object(shared,"_check_quota"), patch.object(shared,"_reserve_read") as reserve, patch.object(shared,"_measure_read") as measured, patch.object(shared,"_raise_on_quota"):
            with self.assertRaisesRegex(RuntimeError,"invalid bounded SDK read response"):
                w.read_recent(LOW,NOW)
            reserve.assert_called_once_with(w.TABLE,w.COLUMNS,1000)
            measured.assert_not_called()
            self.assertEqual(len(c.calls),1)
        c=Client(pages=[])
        with patch.object(w,"table_supabase_client",return_value=c), patch.object(shared,"_check_quota"), patch.object(shared,"_reserve_read",side_effect=shared.SupabaseBudgetError("budget")) as reserve:
            with self.assertRaises(shared.SupabaseBudgetError):
                w.read_recent(LOW,NOW)
            reserve.assert_called_once()
            self.assertEqual(c.calls,[])
    def test_timeout_does_not_save_healthy_report(self):
        c=Client([row(i,NOW) for i in range(1001)],error_at=2)
        with patch.object(w,"table_supabase_client",return_value=c), patch.object(w,"execute_budgeted_read",side_effect=meter),patch.object(w,"safe_json_write") as write:
            # main's runtime bounds differ from fixed fixture; test error using
            # exact page stream rather than assuming live clock.
            with patch.object(w,"read_recent",side_effect=RuntimeError("57014")):
                with self.assertRaisesRegex(RuntimeError,"57014"): w.main()
            write.assert_not_called()
        with self.assertRaisesRegex(RuntimeError,"57014"): self.read(c)
    def test_cap_disables_negative_coverage_claims(self):
        with patch.object(w,"read_recent",return_value=([row(0,NOW)],True)), patch.object(w,"safe_json_write") as write,patch.object(w,"log"):
            w.main()
        report=write.call_args.args[1]
        self.assertTrue(report["scan_capped"])
        self.assertEqual([i["issue"] for i in report["issues"]],["coverage_scan_cap_reached"])
        self.assertIsNone(report["sports"]["MLB"]["missing_core"])
        self.assertIn("not_observed_in_sample",report["sports"]["MLB"])

if __name__=="__main__":
    unittest.main()
