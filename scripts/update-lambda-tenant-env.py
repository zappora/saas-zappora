import json
import os
import subprocess

path = os.path.join(os.path.dirname(__file__), "tmp-lambda-env.json")
payload = {
    "Variables": {
        "TABLE_NAME": "EarlyAccessSignups-dev",
        "ROUTE53_HOSTED_ZONE_ID": "Z03371671AGZU0W8II65W",
        "PREVIEW_JOBS_TABLE": "SF1-Preview-ZapporaJobs-completed-Previews",
        "DEPLOYMENTS_TABLE": "zappora-deployments",
        "SF2_PIPELINE_VERSION": "v2",
        "SF2_STATE_MACHINE_ARN": "arn:aws:states:us-east-1:343665659284:stateMachine:sf2-production-deployment-v2",
        "SF2_STATE_MACHINE_ARN_V2": "arn:aws:states:us-east-1:343665659284:stateMachine:sf2-production-deployment-v2",
        "SF2_STATE_MACHINE_ARN_V1": "arn:aws:states:us-east-1:343665659284:stateMachine:sf2-production-deployment",
        "ONBOARDING_TABLE": "zappora-onboarding",
        "RAZORPAY_KEY_SECRET": "nwe3LuXCq4KVVLCPpMjM56g4",
        "SF2_DEPLOY_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/343665659284/zappora-sf2-deploy.fifo",
        "PRODUCTION_STATE_MACHINE_ARN": "arn:aws:states:us-east-1:343665659284:stateMachine:sf2-production-deployment-v2",
        "COGNITO_USER_POOL_ID": "us-east-1_QV5rdAsN8",
        "METRICS_NAMESPACE": "Zappora/API",
        "PROJECTS_TABLE_NAME": "zappora-projects",
        "ZAPPORA_FRONTEND_URL": "https://zappora.co",
        "PLANS_TABLE": "Plans",
        "COGNITO_REGION": "us-east-1",
        "RAZORPAY_KEY_ID": "rzp_test_TJLXeQ9lhCbg0O",
        "COGNITO_APP_CLIENT_ID": "3g82kingkpkr5r3tiavl3ar6p6",
        "CLOUDFRONT_DISTRIBUTION_IDS": "E3HXZ25EHIYOJP",
        "PAYMENTS_TABLE": "zappora-payments",
        "PRODUCTION_STATE_MACHINE_NAME": "sf2-production-deployment-v2",
        "PRODUCTION_STATE_MACHINE_NAME_V2": "sf2-production-deployment-v2",
        "PRODUCTION_STATE_MACHINE_NAME_V1": "sf2-production-deployment",
        "AMPLIFY_APP_ID": "d20kfrefzf4l9a",
        "ALLOWED_ORIGIN": "https://zappora.co",
        "PREVIEW_STATE_MACHINE_NAME": "sf1-zappora-preview-pipeline-final",
        "TENANTS_TABLE_NAME": "zappora-tenants",
        "TENANT_DATA_TABLE_NAME": "zappora-tenant-data",
        "TENANT_API_BASE_URL": "https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps",
    }
}
with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)

os.environ["AWS_PROFILE"] = "zappora"
file_uri = "file://" + path.replace("\\", "/")
subprocess.run(
    [
        "aws",
        "lambda",
        "update-function-configuration",
        "--function-name",
        "Order-Creation-Lambda",
        "--environment",
        file_uri,
        "--region",
        "us-east-1",
    ],
    check=True,
)
