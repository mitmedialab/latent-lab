"""Threading utilities with Python 3.14 free-threaded (GIL-free) support.

This module provides utilities to detect and leverage Python 3.14's experimental
free-threaded builds (PEP 703), which can disable the GIL for true parallel execution.
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from typing import Optional


def is_gil_enabled() -> bool:
    """Check if the GIL is currently enabled.
    
    Returns:
        True if GIL is enabled (normal Python), False if running in free-threaded mode.
        
    Note:
        - Python < 3.13: Always returns True (GIL always enabled)
        - Python 3.13+: Uses sys._is_gil_enabled() if available
    """
    # Python 3.13+ has sys._is_gil_enabled()
    if hasattr(sys, "_is_gil_enabled"):
        return sys._is_gil_enabled()
    return True


def is_free_threaded_build() -> bool:
    """Check if this is a free-threaded Python build.
    
    Returns:
        True if running on a Python build that supports disabling the GIL.
        
    Note:
        A free-threaded build may still have the GIL enabled at runtime.
        Use is_gil_enabled() to check the runtime state.
    """
    # Check for free-threaded build indicators
    # Python 3.13+ exposes this through sysconfig
    try:
        import sysconfig
        config = sysconfig.get_config_vars()
        # Check for Py_GIL_DISABLED flag
        if config.get("Py_GIL_DISABLED"):
            return True
    except (ImportError, AttributeError):
        pass
    
    # Alternative: check sys.flags (Python 3.14+)
    if hasattr(sys.flags, "nogil"):
        return True
    
    return False


def get_optimal_thread_count(
    task_type: str = "mixed",
    base_count: Optional[int] = None,
) -> int:
    """Get the optimal number of threads based on GIL state and task type.
    
    Args:
        task_type: Type of workload - "cpu", "io", or "mixed"
        base_count: Optional base count to scale from. If None, uses CPU count.
        
    Returns:
        Optimal number of worker threads for the current environment.
    """
    cpu_count = multiprocessing.cpu_count()
    env_workers = os.environ.get("DOCLING_WORKERS")
    
    if env_workers is not None:
        try:
            return max(1, int(env_workers))
        except ValueError:
            pass
    
    if base_count is None:
        base_count = cpu_count
    
    if not is_gil_enabled():
        # GIL is disabled - true parallelism is possible
        # Scale up thread count for CPU-bound work
        if task_type == "cpu":
            # For CPU-bound work without GIL, use more threads (up to CPU count)
            return min(base_count, cpu_count)
        elif task_type == "io":
            # For I/O-bound work, more threads can help overlap waiting
            return min(base_count * 2, cpu_count * 4)
        else:  # mixed
            # For mixed workloads, balance between CPU and I/O
            return min(base_count, cpu_count * 2)
    else:
        # GIL is enabled - threading helps mainly for I/O-bound work
        if task_type == "cpu":
            # CPU-bound with GIL: minimal benefit from threading
            # Still use some threads for pipeline parallelism
            return min(base_count, 4)
        elif task_type == "io":
            # I/O-bound: threading still helps
            return min(base_count * 2, cpu_count * 2)
        else:  # mixed
            return min(base_count, cpu_count)


def get_optimal_batch_size(
    default_size: int,
    task_type: str = "mixed",
) -> int:
    """Get optimal batch size based on GIL state.
    
    Args:
        default_size: Default batch size to use when GIL is enabled.
        task_type: Type of workload - "cpu", "io", or "mixed"
        
    Returns:
        Optimal batch size for the current environment.
    """
    env_batch = os.environ.get("DOCLING_BATCH_SIZE")
    
    if env_batch is not None:
        try:
            return max(1, int(env_batch))
        except ValueError:
            pass
    
    if not is_gil_enabled():
        # Without GIL, larger batches can improve throughput
        # as multiple threads can truly work in parallel
        if task_type == "cpu":
            return default_size * 2
        elif task_type == "io":
            return default_size
        else:
            return int(default_size * 1.5)
    
    return default_size


def get_queue_max_size(
    default_size: int,
) -> int:
    """Get optimal queue max size based on GIL state.
    
    Args:
        default_size: Default queue size.
        
    Returns:
        Optimal queue size for the current environment.
    """
    env_queue = os.environ.get("DOCLING_QUEUE_SIZE")
    
    if env_queue is not None:
        try:
            return max(1, int(env_queue))
        except ValueError:
            pass
    
    if not is_gil_enabled():
        # Larger queues help with parallel execution
        return default_size * 2
    
    return default_size


class GILAwareThreadPoolMixin:
    """Mixin providing GIL-aware thread pool configuration."""
    
    @staticmethod
    def get_pool_config(
        max_workers: Optional[int] = None,
        task_type: str = "mixed",
    ) -> dict:
        """Get ThreadPoolExecutor configuration.
        
        Args:
            max_workers: Maximum workers (None for auto-detect)
            task_type: Type of workload
            
        Returns:
            Dict with max_workers and thread_name_prefix
        """
        workers = (
            max_workers 
            if max_workers is not None 
            else get_optimal_thread_count(task_type)
        )
        
        prefix = "docling-nogil-" if not is_gil_enabled() else "docling-"
        
        return {
            "max_workers": workers,
            "thread_name_prefix": prefix,
        }


# Module-level constants computed once at import time
GIL_ENABLED: bool = is_gil_enabled()
FREE_THREADED_BUILD: bool = is_free_threaded_build()
PYTHON_VERSION: tuple[int, int] = (sys.version_info.major, sys.version_info.minor)

# Log threading mode at import time
import logging
_log = logging.getLogger(__name__)
if FREE_THREADED_BUILD:
    if GIL_ENABLED:
        _log.debug(
            "Python %d.%d free-threaded build detected (GIL currently enabled)",
            *PYTHON_VERSION
        )
    else:
        _log.info(
            "Python %d.%d running in free-threaded mode (GIL disabled) - "
            "parallel execution enabled",
            *PYTHON_VERSION
        )
