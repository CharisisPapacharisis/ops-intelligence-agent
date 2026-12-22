-- Capture a point-in-time evaluation table before simulation batches modify operational data.
CREATE SNAPSHOT TABLE
    `{project_id}.ops_eval_v1.transactions`

CLONE
    `{project_id}.ops_live.transactions`;