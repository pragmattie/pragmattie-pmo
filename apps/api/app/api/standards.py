"""Serve the standards traceability map read-only, with each rule's id and short title. Needs
`standards:read`, which every role has.

The map is one small document, not a growing list, so it is returned whole rather than paged.
It is loaded once per process (`get_standards`). It needs a login, so only the browser may cache
it (`private`), never a shared cache.
"""

from fastapi import APIRouter, Depends, Response

from app.authz import Action, require
from app.standards import StandardsView, standards_view

router = APIRouter(tags=["standards"], dependencies=[Depends(require(Action.STANDARDS_READ))])

CACHE_CONTROL = "private, max-age=3600"


@router.get("/standards", response_model=StandardsView)
def read_standards(response: Response) -> StandardsView:
    response.headers["Cache-Control"] = CACHE_CONTROL
    return standards_view()
