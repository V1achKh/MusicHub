import unittest
from ml.session_coverage import completed_sessions

def event(seq,typ,pos,delta,session="s"):
    return dict(session_id=session,track_id="t",album_id="a",sequence=seq,event_id=f"{session}-{seq}",event_type=typ,position_ms=pos,played_delta_ms=delta,duration_ms=60000,received_at="2026-02-01T00:00:00Z")

class Coverage(unittest.TestCase):
    def test_seek_to_end(self):
        self.assertEqual(completed_sessions([event(0,"start",0,0),event(1,"seek",59000,0),event(2,"ended",60000,1000)]),[])
    def test_full_with_paused_resume(self):
        rows=[event(0,"start",0,0),event(1,"heartbeat",20000,20000),event(2,"pause",23000,3000),event(3,"resume",23000,0),event(4,"heartbeat",43000,20000),event(5,"ended",60000,17000)]
        self.assertEqual(len(completed_sessions(rows)),1)
    def test_overlapping_replays_not_sum(self):
        rows=[event(0,"start",0,0),event(1,"heartbeat",29000,29000),event(2,"seek",0,0),event(3,"heartbeat",29000,29000),event(4,"seek",59000,0),event(5,"ended",60000,1000)]
        self.assertEqual(completed_sessions(rows),[])
    def test_gap_cannot_invent_unseen_progress(self):
        self.assertEqual(completed_sessions([event(0,"start",0,0),event(2,"heartbeat",30000,30000),event(3,"ended",60000,30000)]),[])

if __name__=="__main__":unittest.main()
