"""Conservative local feature extraction from ordered, opted-in player events."""
from itertools import groupby


def completed_sessions(rows):
    """Yield only genuinely covered sessions. Rows ORDER BY session_id,track_id,sequence."""
    results=[]
    for (_,track),seq in groupby(rows,lambda r:(r["session_id"],r["track_id"])):
        intervals=[];last_seq=last_pos=None;active=False;terminal=None;duration=0
        for r in seq:
            typ=r["event_type"];pos=int(r["position_ms"]);duration=max(0,int(r["duration_ms"] or 0))
            contiguous=last_seq is not None and r["sequence"]==last_seq+1
            if active and contiguous and typ in ("heartbeat","pause","ended") and pos>=last_pos:
                # A seek or jump doesn't create coverage. Max 30s of confirmed, positive progress.
                delta=min(30000,max(0,int(r["played_delta_ms"] or 0)),pos-last_pos)
                left=max(0,min(duration,pos-delta));right=max(0,min(duration,pos))
                if right>left: intervals.append((left,right))
            if typ in ("start","resume"):active=True;terminal=None
            elif typ in ("pause","error","manual_skip","ended"):active=False
            if typ=="ended":terminal=r
            elif typ not in ("pause",):terminal=None
            last_seq,last_pos=r["sequence"],pos
        if not terminal or not duration:continue
        covered=0;end=0
        for left,right in sorted(intervals):
            covered+=max(0,right-max(end,left));end=max(end,right)
        if covered>=.8*duration:
            results.append({"id":"session:"+str(terminal["event_id"]),"album_id":terminal["album_id"],
                            "kind":"completed","at":terminal["received_at"],"source":"user"})
    return results
