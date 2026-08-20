"""Database service for SQL operations"""
import pyodbc
from typing import List, Dict, Tuple
from app.config import settings
from app.utils.helpers import convert_json_safe
import logging

logger = logging.getLogger(__name__)

class DatabaseService:
    """Service for database operations"""
    
    def __init__(self):
        self.connection_string = self._build_connection_string()
    
    def _build_connection_string(self) -> str:
        """Build database connection string"""
        return (
            f"DRIVER={{{settings.DB_DRIVER}}};"
            f"SERVER={settings.FABRIC_SERVER};"
            f"DATABASE={settings.FABRIC_DATABASE};"
            "Authentication=ActiveDirectoryPassword;"
            f"UID={settings.FABRIC_USERNAME};"
            f"PWD={settings.FABRIC_PASSWORD};"
            "Encrypt=yes;"
            "TrustServerCertificate=no;"
            "Connection Timeout=30;"
        )
    
    def execute_query(self, sql_query: str) -> Tuple[List[str], List[tuple], List[Dict]]:
        """Execute SQL query and return results"""
        try:
            with pyodbc.connect(self.connection_string) as conn:
                cursor = conn.cursor()
                cursor.execute(sql_query)
                
                columns = [column[0] for column in cursor.description]
                rows = cursor.fetchall()
                
                json_rows = [dict(zip(columns, row)) for row in rows]
                json_rows = convert_json_safe(json_rows)
                
                return columns, rows, json_rows
        except Exception as e:
            logger.error(f"Database execution error: {e}")
            raise
    
    def test_connection(self) -> bool:
        """Test database connection"""
        try:
            with pyodbc.connect(self.connection_string) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT 1")
                return True
        except Exception as e:
            logger.error(f"Database connection test failed: {e}")
            return False
        
        