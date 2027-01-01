#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source scripts/env.sh
python scripts/test_model_http.py
python scripts/test_shared_budget.py
python scripts/test_doc_budget.py
python scripts/test_adaptive_docs.py
python scripts/test_ecnu_routing.py
python scripts/test_speed_features.py
python scripts/test_compare_runs.py
python scripts/test_quality_identity.py
python scripts/test_check_model.py
python scripts/test_production_matrix_e2e.py
python scripts/test_refinement.py
python scripts/test_check_responses.py
python scripts/test_live_progress.py
python scripts/test_doc_diagnostics.py
python scripts/test_data_quality.py
python scripts/test_doc_profile.py
python scripts/test_p12_lite_and_convergence.py
python scripts/test_data_agent.py
python scripts/test_query_transitions.py
python scripts/selection/test_consensus.py
python scripts/selection/test_online.py
