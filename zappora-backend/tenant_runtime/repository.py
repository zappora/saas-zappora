"""DynamoDB persistence for tenant runtime."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import boto3
from boto3.dynamodb.conditions import Key

TENANTS_TABLE = os.environ.get("TENANTS_TABLE_NAME", "zappora-tenants")
TENANT_DATA_TABLE = os.environ.get("TENANT_DATA_TABLE_NAME", "zappora-tenant-data")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tenants_table():
    return boto3.resource("dynamodb").Table(TENANTS_TABLE)


def _data_table():
    return boto3.resource("dynamodb").Table(TENANT_DATA_TABLE)


def get_tenant(tenant_id: str) -> Optional[Dict[str, Any]]:
    response = _tenants_table().get_item(Key={"tenant_id": tenant_id})
    return response.get("Item")


def put_tenant(record: Dict[str, Any]) -> Dict[str, Any]:
    record["updated_at"] = _now_iso()
    if "created_at" not in record:
        record["created_at"] = record["updated_at"]
    _tenants_table().put_item(Item=record)
    return record


def list_entities(tenant_id: str, entity_type: str, limit: int = 100) -> List[Dict[str, Any]]:
    response = _data_table().query(
        IndexName="by-type",
        KeyConditionExpression=Key("tenant_id").eq(tenant_id) & Key("entity_type").eq(entity_type),
        Limit=limit,
        ScanIndexForward=False,
    )
    return response.get("Items", [])


def get_entity(tenant_id: str, entity_sk: str) -> Optional[Dict[str, Any]]:
    response = _data_table().get_item(Key={"tenant_id": tenant_id, "entity_sk": entity_sk})
    return response.get("Item")


def consume_entity(tenant_id: str, entity_sk: str) -> Optional[Dict[str, Any]]:
    """Atomically delete an item and return it (None if absent): single-use tokens, session logout."""
    response = _data_table().delete_item(
        Key={"tenant_id": tenant_id, "entity_sk": entity_sk},
        ReturnValues="ALL_OLD",
    )
    return response.get("Attributes")


def put_entity(tenant_id: str, entity_type: str, payload: Dict[str, Any], entity_id: Optional[str] = None) -> Dict[str, Any]:
    entity_id = entity_id or str(uuid.uuid4())
    entity_sk = f"{entity_type}#{entity_id}"
    now = _now_iso()
    item = {
        "tenant_id": tenant_id,
        "entity_sk": entity_sk,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "created_at": payload.get("created_at") or now,
        "updated_at": now,
        **payload,
    }
    _data_table().put_item(Item=item)
    return item


def seed_entities(tenant_id: str, entities: List[Dict[str, Any]]) -> int:
    count = 0
    for entity in entities:
        put_entity(
            tenant_id,
            entity["entity_type"],
            entity["data"],
            entity_id=entity.get("entity_id"),
        )
        count += 1
    return count
