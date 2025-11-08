"""
Validation helpers for miner service
Wraps validators from main.py to accept private key from request
"""
import asyncio
import datetime
import io
import logging
import os
import re
import sys
import tempfile
import time
from typing import Any, Dict, Optional

import paramiko

logger = logging.getLogger("miner-service-validators")

# Import from main.py - we'll need to get these at runtime
def get_main_validators():
    """Get validator classes from main module"""
    import sys
    import importlib
    
    # Try to get from sys.modules
    main_module = None
    for module_name in ['main', '__main__']:
        if module_name in sys.modules:
            main_module = sys.modules[module_name]
            if hasattr(main_module, 'ProofOfWorkValidator'):
                break
    
    if main_module is None or not hasattr(main_module, 'ProofOfWorkValidator'):
        try:
            main_module = importlib.import_module('main')
        except ImportError:
            return None, None
    
    ProofOfWorkValidator = getattr(main_module, 'ProofOfWorkValidator', None)
    RemoteComputeSpecsDetector = getattr(main_module, 'RemoteComputeSpecsDetector', None)
    
    return ProofOfWorkValidator, RemoteComputeSpecsDetector

def load_private_key_from_string(private_key_str: str, password: Optional[str] = None) -> paramiko.RSAKey:
    """Load RSA private key from string"""
    try:
        # Try loading with password first if provided
        if password:
            try:
                return paramiko.RSAKey.from_private_key(io.StringIO(private_key_str), password=password)
            except:
                pass
        
        # Try without password
        try:
            return paramiko.RSAKey.from_private_key(io.StringIO(private_key_str))
        except:
            # Try with common password "polaris" as fallback
            try:
                return paramiko.RSAKey.from_private_key(io.StringIO(private_key_str), password="polaris")
            except:
                # Try other key types
                try:
                    return paramiko.Ed25519Key.from_private_key(io.StringIO(private_key_str), password=password if password else None)
                except:
                    try:
                        return paramiko.ECDSAKey.from_private_key(io.StringIO(private_key_str), password=password if password else None)
                    except:
                        raise ValueError("Failed to load private key. Check key format and password.")
    except Exception as e:
        logger.error(f"Error loading private key: {str(e)}")
        raise ValueError(f"Invalid private key: {str(e)}")

class ProofOfWorkValidatorWithKey:
    """Wrapper for ProofOfWorkValidator that accepts private key from request"""
    
    def __init__(self, private_key: paramiko.RSAKey):
        self.private_key = private_key
        # Get the validator class from main.py
        ProofOfWorkValidator, _ = get_main_validators()
        if not ProofOfWorkValidator:
            raise ImportError("Could not import ProofOfWorkValidator from main.py")
        
        # Create a temporary validator instance to access methods
        # We'll override the private_key in execute_ssh_command
        self._validator_class = ProofOfWorkValidator
        self._validator_instance = None
    
    async def execute_ssh_command(self, hostname: str, port: int, username: str, command: str, timeout: int = 15) -> str:
        """Execute SSH command using the provided private key"""
        ssh_client = paramiko.SSHClient()
        ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        try:
            # Run SSH connection in executor to avoid blocking
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: ssh_client.connect(
                    hostname=hostname,
                    port=port,
                    username=username,
                    pkey=self.private_key,
                    timeout=timeout,
                    banner_timeout=timeout
                )
            )
            
            stdin, stdout, stderr = ssh_client.exec_command(command, timeout=timeout)
            output = stdout.read().decode('utf-8').strip()
            error = stderr.read().decode('utf-8').strip()
            
            return output if output else f"No output. Stderr: {error}"
            
        except Exception as e:
            logger.warning(f"SSH command failed: {str(e)[:100]}")
            return f"Error: {type(e).__name__}"
        finally:
            try:
                ssh_client.close()
            except:
                pass
    
    async def validate_machine(self, request, private_key: paramiko.RSAKey) -> Any:
        """Validate machine using the provided private key"""
        # Get validator class
        ProofOfWorkValidator, _ = get_main_validators()
        if not ProofOfWorkValidator:
            raise ImportError("Could not import ProofOfWorkValidator from main.py")
        
        # Create a temporary validator instance
        # We need to monkey-patch the execute_ssh_command method to use our private key
        validator = ProofOfWorkValidator.__new__(ProofOfWorkValidator)
        validator.private_key = private_key
        
        # Override execute_ssh_command to use our private key
        original_execute = validator.execute_ssh_command if hasattr(validator, 'execute_ssh_command') else None
        
        async def execute_with_key(hostname: str, port: int, username: str, command: str, timeout: int = 15) -> str:
            return await self.execute_ssh_command(hostname, port, username, command, timeout)
        
        validator.execute_ssh_command = execute_with_key
        
        # Copy other methods from the class
        if hasattr(ProofOfWorkValidator, 'calculate_cpu_score'):
            validator.calculate_cpu_score = ProofOfWorkValidator.calculate_cpu_score.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, 'calculate_gpu_score'):
            validator.calculate_gpu_score = ProofOfWorkValidator.calculate_gpu_score.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, 'quick_cpu_benchmark'):
            validator.quick_cpu_benchmark = ProofOfWorkValidator.quick_cpu_benchmark.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, 'determine_qualification_tier'):
            validator.determine_qualification_tier = ProofOfWorkValidator.determine_qualification_tier.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, '_parse_windows_results'):
            validator._parse_windows_results = ProofOfWorkValidator._parse_windows_results.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, '_parse_macos_results'):
            validator._parse_macos_results = ProofOfWorkValidator._parse_macos_results.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, '_parse_linux_results'):
            validator._parse_linux_results = ProofOfWorkValidator._parse_linux_results.__get__(validator, ProofOfWorkValidator)
        if hasattr(ProofOfWorkValidator, '_cross_platform_benchmark'):
            validator._cross_platform_benchmark = ProofOfWorkValidator._cross_platform_benchmark.__get__(validator, ProofOfWorkValidator)
        
        # Call validate_machine
        return await validator.validate_machine(request)

class RemoteComputeSpecsDetectorWithKey:
    """Wrapper for RemoteComputeSpecsDetector that accepts private key from request"""
    
    async def detect_remote_specs(self, request, private_key: paramiko.RSAKey) -> Any:
        """Detect remote specs using the provided private key"""
        # Get detector class
        _, RemoteComputeSpecsDetector = get_main_validators()
        if not RemoteComputeSpecsDetector:
            raise ImportError("Could not import RemoteComputeSpecsDetector from main.py")
        
        # Create detector instance
        detector = RemoteComputeSpecsDetector.__new__(RemoteComputeSpecsDetector)
        
        # Create a modified request that uses the private key
        # The detector expects miner_ssh_private_key in the request
        import copy
        modified_request = copy.copy(request)
        modified_request.miner_ssh_private_key = private_key
        
        # Create SSH client and connect
        ssh_client = paramiko.SSHClient()
        ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        try:
            # Connect using the private key
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: ssh_client.connect(
                    hostname=request.ip,
                    port=request.port,
                    username=request.username,
                    pkey=private_key,
                    timeout=request.timeout,
                    allow_agent=False,
                    look_for_keys=False
                )
            )
            
            # Copy methods from detector class
            if hasattr(RemoteComputeSpecsDetector, 'execute_ssh_command'):
                detector.execute_ssh_command = RemoteComputeSpecsDetector.execute_ssh_command.__get__(detector, RemoteComputeSpecsDetector)
            if hasattr(RemoteComputeSpecsDetector, 'setup_ssh_key_access'):
                detector.setup_ssh_key_access = RemoteComputeSpecsDetector.setup_ssh_key_access.__get__(detector, RemoteComputeSpecsDetector)
            if hasattr(RemoteComputeSpecsDetector, 'transfer_and_run_detection_script'):
                detector.transfer_and_run_detection_script = RemoteComputeSpecsDetector.transfer_and_run_detection_script.__get__(detector, RemoteComputeSpecsDetector)
            
            # Setup SSH key access (optional - may not be needed)
            # await detector.setup_ssh_key_access(ssh_client)
            
            # Run detection script
            compute_specs = await detector.transfer_and_run_detection_script(ssh_client, request.ip, request.port, request.username)
            
            # Create result
            from services.miner_service.validation_router import RemoteComputeSpecsResult
            result = RemoteComputeSpecsResult(
                ip=request.ip,
                port=request.port,
                username=request.username,
                success=True,
                compute_specs=compute_specs,
                timestamp=datetime.datetime.utcnow().isoformat(),
                processing_time_ms=0
            )
            
            return result
            
        except Exception as e:
            logger.error(f"Error detecting remote specs: {str(e)}")
            from services.miner_service.validation_router import RemoteComputeSpecsResult
            result = RemoteComputeSpecsResult(
                ip=request.ip,
                port=request.port,
                username=request.username,
                success=False,
                compute_specs=None,
                error_message=str(e),
                timestamp=datetime.datetime.utcnow().isoformat(),
                processing_time_ms=0
            )
            return result
        finally:
            if ssh_client:
                ssh_client.close()

