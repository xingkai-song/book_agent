class Problem(Exception):
    def __init__(self, message, status=400, code="invalid", **info):
        self.status = status
        self.data = {"error": message, "code": code, **info}
        super().__init__(message)
