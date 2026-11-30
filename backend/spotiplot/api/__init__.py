from fastapi import Request

from spotiplot.context import AppContext


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx
