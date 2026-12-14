# RCA: previews and live sites without login/signup; dashboard stuck (2026-12-14)

Account 343665659284. Reported on preview `17648638-…` and live app `main.d2gxewf6we394t.amplifyapp.com`.

## Root causes

| # | Symptom | Cause | Fix |
|---|---|---|---|
| 1 | Preview: no login/signup/booking/dashboard | Preview CSP `script-src` allowed only `*.cloudfront.net`; SF1 injected runtime from `https://zappora.co/preview/` (blocked). The workspace proxy kept the old injection because `_has_v4_injection` ignored the asset host. | Runtime assets published to the CDN `/runtime/`; `ZAPPORA_PREVIEW_ASSETS_URL` → CDN on SF1 + platform Lambdas; CSP built from configured asset origins (`html_completeness._runtime_asset_origins`); proxy re-injects when the host differs; 13 stored previews rewritten (backup: `s3://zappora-previews-343665659284/backups/previews-20261214/`). |
| 2 | Live site: buttons inert, no `/admin` | `production-runtime-loader.js` returned 403: `runtime/` was never uploaded in this account. `sync-production-runtime-s3.ps1` targeted `zappora-previews-prod-sf1` (another account). | 21 runtime/preview files uploaded; sync script bucket fixed and preview files added; CloudFront `/runtime/*` invalidated. |
| 3 | Dashboard opened the preview, not the live app | SF2 v2 output keeps `liveUrl` under `stage.result.summary`; `describe_deployment` read only top-level keys and fell back to the preview URL. | `step_functions_service._lift_v2_deploy_summary`. |
| 4 | SF2 "passed" while broken | `runtimeAssets` was a static check that skipped (files not in the Lambda package); nothing fetched the live loader. | `production_e2e_gate.validate_live_runtime_reachable` (loader + bridge + app shell must be 200 from a CSP-allowed host); `frontend/runtime` packaged into Lambdas. |
| 5 | Newest preview had 0 hooks | Model omitted `data-zp-action`; quality check did not look for it. | `preview_html_service.tag_action_ctas` hooks obvious Book/Login/Sign-up CTAs; runtime fallback bar still covers login. |
| 6 | Deployment stuck `deploying`; no cross-device dashboard | Deployed SF2 v2 has no Finalize task (repo ASL does); records only updated by status polls; dashboard read browser storage only. | ProductionQA pass checkpoints `ready`/100 with live + admin URLs; `owner_user_id` saved on deploy; `GET /api/v1/deployments`; dashboard hydrates from it. |
| 7 | Test suite deployed real apps | `test_golden_path_verticals` / `TestFullPipeline` call the real pipeline. | Skipped unless `ZAPPORA_LIVE_E2E=1`. |

## Known remaining gaps
- Deployed state machine `zappora-sf2-production-v2` differs from `infra/step-functions/sf2-production-deployment-v2.asl.json`
  (no QA spec/backend/frontend, infra, mobile, Finalize tasks; no `zappora-sf2-stage-finalize` Lambda).
  Re-aligning needs new Lambdas and an ASL deploy.
- `zappora-projects` is unused by the current deploy flow (last write 2026-12-06).
- `tests/test_sf2_hybrid.py::test_healthcare_pipeline_blocked` fails on main (pipeline stops at QASpec, not at the
  vertical block); pre-existing.
