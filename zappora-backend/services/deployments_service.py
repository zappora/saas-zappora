import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import ClientError


def _table():
    name = os.environ.get("DEPLOYMENTS_TABLE")
    if not name:
        return None
    return boto3.resource("dynamodb").Table(name)


def list_deployments_for_owner(owner_user_id: str, limit: int = 50) -> list[Dict[str, Any]]:
    """Deployments started by this platform user (Cognito sub), newest first.

    shortcut: table scan with a filter; fine at current size (<100 items). Add a GSI on owner_user_id
    before the table grows past a few thousand items.
    """
    table = _table()
    if table is None or not owner_user_id:
        return []
    kwargs: Dict[str, Any] = {
        "FilterExpression": "owner_user_id = :o",
        "ExpressionAttributeValues": {":o": owner_user_id},
    }
    items: list[Dict[str, Any]] = []
    while True:
        page = table.scan(**kwargs)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    items.sort(key=lambda i: str(i.get("created_at") or ""), reverse=True)
    return items[:limit]


def save_deployment(
    deployment_id: str,
    deployment: Dict[str, Any],
    payload: Dict[str, Any],
    *,
    owner_user_id: str = "",
) -> None:
    table = _table()
    if table is None:
        return
    now = datetime.now(timezone.utc).isoformat()
    item = {
        "owner_user_id": owner_user_id,
        "deployment_id": deployment_id,
        "status": deployment.get("status", "queued"),
        "percent": deployment.get("percent", 0),
        "stages": deployment.get("stages", []),
        "execution_arn": deployment.get("executionArn", ""),
        "workspace_id": deployment.get("workspaceId", ""),
        "tenant_id": deployment.get("tenantId", ""),
        "organization_id": deployment.get("organizationId", ""),
        "domain": deployment.get("domain", {}),
        "payload": json.dumps(payload),
        "created_at": now,
        "updated_at": now,
    }
    _table().put_item(Item=item)


def _build_update_expression(updates: Dict[str, Any]) -> tuple[str, Dict[str, str], Dict[str, Any]]:
    names: Dict[str, str] = {}
    values: Dict[str, Any] = {}
    parts = []
    for index, (key, value) in enumerate(updates.items()):
        name_token = f"#n{index}"
        value_token = f":v{index}"
        names[name_token] = key
        values[value_token] = value
        parts.append(f"{name_token} = {value_token}")
    return "SET " + ", ".join(parts), names, values


def update_deployment(deployment_id: str, updates: Dict[str, Any]) -> None:
    table = _table()
    if table is None:
        return
    updates = {**updates, "updated_at": datetime.now(timezone.utc).isoformat()}
    expression, names, values = _build_update_expression(updates)
    table.update_item(
        Key={"deployment_id": deployment_id},
        UpdateExpression=expression,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def get_deployment(deployment_id: str) -> Optional[Dict[str, Any]]:
    table = _table()
    if table is None:
        return None
    try:
        response = _table().get_item(Key={"deployment_id": deployment_id})
    except ClientError as exc:
        raise RuntimeError(f"DynamoDB error: {exc.response['Error']['Message']}") from exc

    item = response.get("Item")
    if not item:
        return None

    return {
        "deploymentId": item["deployment_id"],
        "id": item["deployment_id"],
        "executionArn": item.get("execution_arn") or item.get("executionArn"),
        "status": item.get("status", "queued"),
        "percent": int(item.get("percent", 0)),
        "estimatedSecondsRemaining": int(item.get("estimated_seconds_remaining", 0)),
        "stages": item.get("stages", []),
        "domain": item.get("domain", {}),
        "artifacts": item.get("artifacts", {}),
        "payload": item.get("payload", ""),
        "preview": item.get("preview", {}),
        "workspace": item.get("workspace", {}),
    }
