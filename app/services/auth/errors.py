from fastapi import HTTPException, status


def session_error(code: str, message: str, http_status: int = status.HTTP_401_UNAUTHORIZED) -> HTTPException:
    return HTTPException(http_status, {"code": code, "message": message})
