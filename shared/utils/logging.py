"""
Centralized logging utility for LatentLab services.

Provides structured logging with:
- Console output
- Structured formatting
- Simple initialization: logger = get_logger()
"""

import logging
import sys
from pathlib import Path
from typing import Optional
from enum import Enum

class LogLevel(Enum):
    """Standard logging levels."""
    DEBUG = logging.DEBUG
    INFO = logging.INFO  
    WARNING = logging.WARNING
    ERROR = logging.ERROR
    CRITICAL = logging.CRITICAL


class ConsoleFormatter(logging.Formatter):
    """Formatter for console output."""
    
    def __init__(self, service_name: str = "service"):
        self.service_name = service_name
        
        # Create format string
        fmt = f"[%(asctime)s] [{service_name}] %(levelname)-8s %(name)s: %(message)s"
        super().__init__(fmt, datefmt='%Y-%m-%d %H:%M:%S')
    
    def format(self, record):
        # Format the message
        formatted = super().format(record)
        return formatted


class LatentLabLogger:
    """
    Main logger class for LatentLab services.
    
    Features:
    - Console output
    - Context-aware formatting
    - Easy service integration
    """
    
    def __init__(
        self,
        service_name: str = "latentlab",
        log_level: LogLevel = LogLevel.INFO,
        enable_console_logging: bool = True,
        logger_name: Optional[str] = None,
    ):
        """
        Initialize the logger.
        
        Args:
            service_name: Name of the service (e.g., "processing_server")
            log_level: Minimum log level to capture
            enable_console_logging: Whether to log to console
            logger_name: Name for the logger instance
        """
        self.service_name = service_name
        self.log_level = log_level
        
        # Setup logger
        self.logger_name = logger_name or service_name
        self.logger = logging.getLogger(self.logger_name)
        self.logger.setLevel(log_level.value)
        
        # Clear any existing handlers
        self.logger.handlers.clear()
        
        # Setup console logging
        if enable_console_logging:
            self._setup_console_handler()
    
    def _setup_console_handler(self):
        """Setup console output."""
        console_handler = logging.StreamHandler(sys.stdout)
        console_formatter = ConsoleFormatter(service_name=self.service_name)
        console_handler.setFormatter(console_formatter)
        console_handler.setLevel(self.log_level.value)
        self.logger.addHandler(console_handler)
    
    def _split_logging_kwargs(self, kwargs: dict):
        """
        Separate logging kwargs into reserved kwargs that should be passed
        directly to the logging call, and extra kwargs that can go into `extra`.
        """
        reserved_keys = {"exc_info", "stack_info", "stacklevel"}
        reserved = {k: kwargs[k] for k in list(kwargs.keys()) if k in reserved_keys}
        extra = {k: kwargs[k] for k in list(kwargs.keys()) if k not in reserved_keys}
        return reserved, extra

    def debug(self, message: str, **kwargs):
        """Log debug message."""
        reserved, extra = self._split_logging_kwargs(kwargs)
        self.logger.debug(message, extra=extra if extra else None, **reserved)
    
    def info(self, message: str, **kwargs):
        """Log info message."""
        reserved, extra = self._split_logging_kwargs(kwargs)
        self.logger.info(message, extra=extra if extra else None, **reserved)
    
    def warning(self, message: str, **kwargs):
        """Log warning message."""
        reserved, extra = self._split_logging_kwargs(kwargs)
        self.logger.warning(message, extra=extra if extra else None, **reserved)
    
    def error(self, message: str, **kwargs):
        """Log error message."""
        reserved, extra = self._split_logging_kwargs(kwargs)
        self.logger.error(message, extra=extra if extra else None, **reserved)
    
    def exception(self, message: str, **kwargs):
        """Log exception with traceback."""
        reserved, extra = self._split_logging_kwargs(kwargs)
        # Ensure exc_info is True for exception()
        if "exc_info" not in reserved:
            reserved["exc_info"] = True
        self.logger.exception(message, extra=extra if extra else None, **reserved)


# Global logger instance (lazy-loaded)
_global_logger: Optional[LatentLabLogger] = None


def get_logger() -> LatentLabLogger:
    """
    Get or create the global logger instance.
    
    This is the main function to use everywhere: logger = get_logger()
    """
    global _global_logger
    if _global_logger is None:
        service_name = _detect_service_name()
        log_level = LogLevel.INFO
        
        _global_logger = LatentLabLogger(
            service_name=service_name,
            log_level=log_level,
        )
    return _global_logger


def _detect_service_name() -> str:
    """Detect the service name from environment or current directory."""
    # Try to detect from current working directory
    cwd = Path.cwd().name
    if "processing_server" in cwd:
        return "processing_server"
    elif "app_server" in cwd:
        return "app_server"
    else:
        return "latentlab"
