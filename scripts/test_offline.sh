#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source scripts/env.sh
python scripts/test_model_http.py
python scripts/test_shared_budget.py
python scripts/test_ecnu_routing.py
python scripts/test_speed_features.py
python scripts/test_compare_runs.py
python scripts/test_quality_identity.py
python scripts/test_s1_validation.py
python scripts/test_s2_evidence.py
python scripts/test_s3_repair_and_e2e.py
python scripts/test_check_model.py
python scripts/test_production_matrix_e2e.py
python scripts/test_refinement.py
python scripts/test_continue_b5.py
python scripts/test_live_progress.py
