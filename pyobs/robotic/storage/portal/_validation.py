from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from pyobs.object import Object

ModelType = TypeVar("ModelType", bound=BaseModel)


def validate_portal_payload(obj: Object, model: type[ModelType], data: Any) -> ModelType:
    """Validate a row of a pyobs-portal API response, ignoring fields pyobs-core does not know.

    pyobs models default to ``extra="forbid"`` to catch typos in user-authored config, but a site
    can run an older pyobs-core than the portal it polls. A field the portal adds must not turn
    into a ``ValidationError`` on every poll (pyobs-core#1200). ``extra="ignore"`` is passed at
    validation time rather than set on the model classes, so the same classes keep ``forbid`` for
    hand-written YAML (e.g. ``YamlTaskArchive``). Ignored fields never reach the model, so they do
    not show up in ``model_dump()`` comparisons either.

    This covers the top level only. Nested polymorphic models (targets, constraints, merits) are
    re-validated by `PolymorphicBaseModel` without the runtime ``extra`` and keep ``forbid`` on
    purpose: they are pyobs-core types, and the portal builds their forms from core's
    ``model_json_schema()``, so it only sends nested fields core already has. The top-level fields
    of tasks, projects and observations are the portal's own and are the ones that drift.

    `pyobs.robotic.instruments._ForwardCompatibleModel` solves the same problem at class level,
    which is fine there because those models are only ever read from the portal.

    Every reader of portal payloads should go through this function.
    """
    return obj.pyobs_model_validate(model, data, extra="ignore")


__all__ = ["validate_portal_payload"]
