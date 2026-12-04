import hashlib
import json


# Fractional cutoffs keep later evidence in the same second out of saved windows.
# Keep the established second-based ordering for existing evidence signatures.
_NEW_NODES = """
SELECT id,label,substr(axiom,1,800) axiom,substr(failure_boundary,1,400) failure_boundary
FROM cognitive_nodes
WHERE deleted_at IS NULL AND revoked=0 AND kind IN ('verified','delta')
  AND julianday(created_at) BETWEEN julianday(?) AND julianday(?)
ORDER BY datetime(created_at) DESC,id LIMIT 24
"""
_OPEN_NOTES = """
WITH active_notes AS (
    SELECT s.id,s.title label,s.domain,substr(p.raw_content,1,800) content,
           (SELECT substr(d.question,1,400) FROM drill_sessions d JOIN segments g ON g.id=d.segment_id
            WHERE g.source_id=s.id ORDER BY datetime(d.updated_at) DESC,d.id LIMIT 1) last_drill_question,
           max(julianday(s.created_at),coalesce(julianday(p.updated_at),0),
               coalesce((SELECT max(julianday(d.updated_at)) FROM drill_sessions d
                         JOIN segments g ON g.id=d.segment_id WHERE g.source_id=s.id),0)) activity_at
    FROM sources s JOIN source_payloads p ON p.source_id=s.id
    WHERE s.deleted_at IS NULL AND trim(p.raw_content)<>''
      AND NOT EXISTS (SELECT 1 FROM cognitive_nodes n LEFT JOIN segments g ON g.id=n.segment_id
                      WHERE n.deleted_at IS NULL AND n.revoked=0 AND n.kind IN ('verified','delta')
                        AND (n.source_id=s.id OR g.source_id=s.id))
)
SELECT id,label,domain,content,last_drill_question FROM active_notes
WHERE activity_at BETWEEN julianday(?) AND julianday(?)
ORDER BY datetime(activity_at) DESC,id LIMIT 30
"""
_RISKS = """
WITH axiom_links AS (
    SELECT n.id node_id,n.label node_label,substr(n.axiom,1,800) axiom,substr(n.failure_boundary,1,400) failure_boundary,
           d.id decision_id,d.question decision_label,d.status,d.created_at decision_created_at,
           substr(d.conclusion,1,800) conclusion
    FROM decisions d
    JOIN decision_evidences e ON e.decision_id=d.id AND e.evidence_type='axiom'
    JOIN cognitive_nodes n ON n.id=e.node_id
    WHERE d.deleted_at IS NULL AND n.deleted_at IS NULL AND n.revoked=0 AND n.kind IN ('verified','delta')
      AND julianday(n.created_at)<julianday(:start)
), evidence AS (
    SELECT p.*,'falsified_review' signal,NULL fact_excerpt,max(datetime(h.acted_at)) signal_at
    FROM axiom_links p JOIN human_actions h ON h.entity_id=p.decision_id
    WHERE p.status='falsified' AND h.entity_type='decision' AND h.action='review_falsify'
      AND julianday(h.acted_at) BETWEEN julianday(:start) AND julianday(:end)
    GROUP BY p.node_id,p.decision_id
    UNION ALL
    SELECT p.*,'pending_fact' signal,substr(g.content,1,800) fact_excerpt,datetime(p.decision_created_at) signal_at
    FROM axiom_links p
    JOIN decision_evidences f ON f.decision_id=p.decision_id AND f.evidence_type='fact'
    JOIN sources s ON s.id=f.source_id AND s.deleted_at IS NULL
    JOIN segments g ON g.id=f.segment_id AND g.source_id=s.id
    WHERE p.status='tracking' AND trim(g.content)<>''
      AND julianday(p.decision_created_at) BETWEEN julianday(:start) AND julianday(:end)
)
SELECT * FROM evidence ORDER BY signal,signal_at DESC,node_id,decision_id,fact_excerpt LIMIT 20
"""
_ACTIVITY = """
SELECT EXISTS(
    SELECT 1 FROM sources s LEFT JOIN source_payloads p ON p.source_id=s.id
    WHERE s.deleted_at IS NULL AND julianday(coalesce(p.updated_at,s.created_at)) BETWEEN julianday(:start) AND julianday(:end)
    UNION ALL SELECT 1 FROM cognitive_nodes WHERE deleted_at IS NULL AND revoked=0
      AND julianday(created_at) BETWEEN julianday(:start) AND julianday(:end)
    UNION ALL SELECT 1 FROM guoxue_reflections WHERE deleted_at IS NULL
      AND julianday(created_at) BETWEEN julianday(:start) AND julianday(:end)
    UNION ALL SELECT 1 FROM decisions WHERE deleted_at IS NULL
      AND julianday(created_at) BETWEEN julianday(:start) AND julianday(:end)
    UNION ALL SELECT 1 FROM human_actions h JOIN decisions d ON d.id=h.entity_id
      WHERE h.entity_type='decision' AND d.deleted_at IS NULL
        AND julianday(h.acted_at) BETWEEN julianday(:start) AND julianday(:end)
)
"""


def evidence_for_window(conn, window):
    _, _, start, end = window
    evidence = {
        "new_cognition": [dict(row) for row in conn.execute(_NEW_NODES, (start, end))],
        "recurring_question": [dict(row) for row in conn.execute(_OPEN_NOTES, (start, end))],
        "axiom_risk": [dict(row) for row in conn.execute(_RISKS, {"start": start, "end": end})],
    }
    active = any(evidence.values()) or conn.execute(_ACTIVITY, {"start": start, "end": end}).fetchone()[0]
    encoded = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
    return evidence, hashlib.sha256(encoded.encode()).hexdigest(), bool(active)
