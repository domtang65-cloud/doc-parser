'''
异常层，统一处理项目中出现的异常
带错误码和HTTP状态码
'''
class AppError(Exception):
    code : str = 'APP_ERROR'
    http_status : int = 500

    def __init__(self, message : str ,details : dict | None = None):
        self.message = message
        self.details = details or {}
        super().__init__(self.message)

class FileTypeNotAllowed(AppError):
    code = 'FILE_TYPE_NOT_ALLOWED'
    http_status  = 415

class FileTooLarge(AppError):
    code = 'FILE_TOO_LARGE'
    http_status  = 413

class ParseFailed(AppError):
    code = 'PARSE_FAILED'
    http_status  = 422

class NotFound(AppError):
    code = 'NOT_FOUND'
    http_status  = 404

class Unauthorized(AppError):
    '''401：没登录、token 无效/过期、密码错。

    headers 会给到响应头上——按 HTTP 规范 401 必须带 WWW-Authenticate，
    否则客户端/网关不知道该用哪种认证方式重试。
    '''
    code = 'UNAUTHORIZED'
    http_status  = 401

    def __init__(self, message : str ,details : dict | None = None):
        super().__init__(message, details)
        self.headers = {'WWW-Authenticate': 'Bearer'}

class ServiceUnavailable(AppError):
    '''503：依赖没装好/下游暂时不可用（比如这台机器没装 RAG 依赖）'''
    code = 'SERVICE_UNAVAILABLE'
    http_status  = 503
