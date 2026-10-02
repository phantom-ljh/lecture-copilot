from fastapi import HTTPException
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private_handler(request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                # Do not echo private input (or invalid Unicode) into validation responses.
                errors = [
                    {key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()
                ]
                response = JSONResponse(status_code=422, content={"detail": errors})
            except HTTPException as exc:
                response = await http_exception_handler(request, exc)
            response.headers["Cache-Control"] = "no-store"
            return response

        return private_handler
