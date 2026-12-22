DELETE FROM bnet_auth_flow WHERE payload::jsonb->>'mode' = 'recover';
DROP TABLE bnet_recovery;
