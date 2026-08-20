"""Custom exceptions"""

class DataSmartException(Exception):
    """Base exception for the API"""
    
    def __init__(self, message: str, status_code: int = 500, detail: str = None):
        self.message = message
        self.status_code = status_code
        self.detail = detail
        super().__init__(self.message)

class TableNotFoundException(DataSmartException):
    """Raised when no relevant tables are found"""
    
    def __init__(self, message: str = "No relevant tables found"):
        super().__init__(message, status_code=404)

class SQLGenerationException(DataSmartException):
    """Raised when SQL generation fails"""
    
    def __init__(self, message: str = "Failed to generate SQL"):
        super().__init__(message, status_code=500)

class DatabaseException(DataSmartException):
    """Raised when database operations fail"""
    
    def __init__(self, message: str = "Database operation failed"):
        super().__init__(message, status_code=500)
