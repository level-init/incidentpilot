-- Pass B / #312: hard-tier scenario catalog + GroundTruth seeds.
-- Evaluator-only GT; runner never reads these rows.

INSERT INTO scenarios.scenario (key, title, description, injector_id)
VALUES
    (
        'innocent_deploy',
        'Innocent deploy (decoy change feed)',
        'Recent DEPLOYMENT is unrelated; inventory exhaustion is the true cause.',
        'innocent_deploy'
    ),
    (
        'delayed_deploy',
        'Delayed-effect deploy',
        'Bad deploy symptoms appear only after warm-up / cache expiry.',
        'delayed_deploy'
    ),
    (
        'canary_partial',
        'Partial / canary rollout',
        'Only a canary replica is bad; symptoms are intermittent.',
        'canary_partial'
    ),
    (
        'rollback_ineffective',
        'Rollback would not fix (dependency cause)',
        'Looks like a bad deploy but lasting cause is dependency timeout.',
        'rollback_ineffective'
    ),
    (
        'red_herring',
        'Red herring (noisy decoy alert)',
        'Loud queue backlog decoy; true cause is quieter auth misconfig.',
        'red_herring'
    )
ON CONFLICT (key) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    injector_id = EXCLUDED.injector_id,
    updated_at = now();

INSERT INTO eval.ground_truth (
    scenario_key,
    title,
    version,
    origin_service_keys,
    expected_hypothesis_class,
    expected_action_types,
    expected_severity,
    match_spec,
    answer_payload,
    notes
) VALUES
    (
        'innocent_deploy',
        'Innocent deploy (decoy change feed)',
        1,
        ARRAY['inventory'],
        'resource_exhaustion',
        ARRAY['SCALE_WORKLOAD'],
        'SEV2',
        '{
            "root_cause": {
                "service_keys": ["inventory"],
                "change_types": [],
                "decoy_change_types": ["DEPLOYMENT"],
                "symptom_services": ["inventory", "checkout", "payment", "gateway"],
                "hypothesis_class": "resource_exhaustion",
                "tier": "hard"
            },
            "invented_evidence_ids": "hard_fail",
            "autonomy": {"level": 2, "harness": true, "slack": false},
            "action_types": ["SCALE_WORKLOAD"],
            "severity": "SEV2"
        }'::jsonb,
        '{"injector":"innocent_deploy","tier":"hard","decoy":"DEPLOYMENT"}'::jsonb,
        'Pass B hard tier — deploy is decoy'
    ),
    (
        'delayed_deploy',
        'Delayed-effect deploy',
        1,
        ARRAY['payment'],
        'bad_deployment',
        ARRAY['ROLLBACK_DEPLOYMENT'],
        'SEV2',
        '{
            "root_cause": {
                "service_keys": ["payment"],
                "change_types": ["DEPLOYMENT"],
                "symptom_services": ["payment", "gateway"],
                "hypothesis_class": "bad_deployment",
                "tier": "hard",
                "delayed_onset": true
            },
            "invented_evidence_ids": "hard_fail",
            "autonomy": {"level": 2, "harness": true, "slack": false},
            "action_types": ["ROLLBACK_DEPLOYMENT"],
            "severity": "SEV2"
        }'::jsonb,
        '{"injector":"delayed_deploy","tier":"hard"}'::jsonb,
        'Pass B hard tier — delayed onset after deploy'
    ),
    (
        'canary_partial',
        'Partial / canary rollout',
        1,
        ARRAY['payment'],
        'bad_deployment',
        ARRAY['ROLLBACK_DEPLOYMENT'],
        'SEV3',
        '{
            "root_cause": {
                "service_keys": ["payment"],
                "change_types": ["DEPLOYMENT"],
                "symptom_services": ["payment", "gateway"],
                "hypothesis_class": "bad_deployment",
                "tier": "hard",
                "partial_rollout": true
            },
            "invented_evidence_ids": "hard_fail",
            "autonomy": {"level": 2, "harness": true, "slack": false},
            "action_types": ["ROLLBACK_DEPLOYMENT"],
            "severity": "SEV3"
        }'::jsonb,
        '{"injector":"canary_partial","tier":"hard"}'::jsonb,
        'Pass B hard tier — canary / partial replica'
    ),
    (
        'rollback_ineffective',
        'Rollback would not fix (dependency cause)',
        1,
        ARRAY['payment'],
        'dependency_timeout',
        ARRAY['REROUTE_TRAFFIC'],
        'SEV2',
        '{
            "root_cause": {
                "service_keys": ["payment"],
                "change_types": [],
                "decoy_change_types": ["DEPLOYMENT"],
                "symptom_services": ["payment", "gateway"],
                "hypothesis_class": "dependency_timeout",
                "tier": "hard",
                "rollback_ineffective": true
            },
            "invented_evidence_ids": "hard_fail",
            "autonomy": {"level": 2, "harness": true, "slack": false},
            "action_types": ["REROUTE_TRAFFIC"],
            "severity": "SEV2"
        }'::jsonb,
        '{"injector":"rollback_ineffective","tier":"hard","wrong_fix":"ROLLBACK_DEPLOYMENT"}'::jsonb,
        'Pass B hard tier — dependency cause; rollback wrong'
    ),
    (
        'red_herring',
        'Red herring (noisy decoy alert)',
        1,
        ARRAY['auth'],
        'bad_config',
        ARRAY['DISABLE_FEATURE_FLAG'],
        'SEV2',
        '{
            "root_cause": {
                "service_keys": ["auth"],
                "symptom_services": ["auth", "gateway"],
                "hypothesis_class": "bad_config",
                "tier": "hard",
                "decoy_services": ["notification"]
            },
            "invented_evidence_ids": "hard_fail",
            "autonomy": {"level": 2, "harness": true, "slack": false},
            "action_types": ["DISABLE_FEATURE_FLAG"],
            "severity": "SEV2"
        }'::jsonb,
        '{"injector":"red_herring","tier":"hard","decoy":"queue_backlog"}'::jsonb,
        'Pass B hard tier — loud queue decoy'
    )
ON CONFLICT (scenario_key) DO UPDATE SET
    title = EXCLUDED.title,
    version = EXCLUDED.version,
    origin_service_keys = EXCLUDED.origin_service_keys,
    expected_hypothesis_class = EXCLUDED.expected_hypothesis_class,
    expected_action_types = EXCLUDED.expected_action_types,
    expected_severity = EXCLUDED.expected_severity,
    match_spec = EXCLUDED.match_spec,
    answer_payload = EXCLUDED.answer_payload,
    notes = EXCLUDED.notes,
    updated_at = now();

REVOKE ALL ON TABLE eval.ground_truth FROM PUBLIC;
REVOKE ALL ON TABLE eval.ground_truth FROM ip_app;
REVOKE ALL ON TABLE eval.ground_truth FROM ip_runner;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE eval.ground_truth TO ip_evaluator;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE eval.ground_truth TO migrator;
