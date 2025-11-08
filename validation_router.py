"""
Miner Service Validation Router
Provides validation endpoints that accept private key from request (not hardcoded)
"""
import asyncio
import datetime
import io
import logging
import os
import re
import tempfile
from typing import Any, Dict, List, Optional

import paramiko
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("miner-service-validation")

# Create router
router = APIRouter(tags=["Miner Validation"])

# ============================================================================
# Request/Response Models
# ============================================================================

class SSHConnectionTest(BaseModel):
    """Model for SSH connection test parameters"""
    ip: str = Field(..., description="IP address to test")
    port: int = Field(22, description="SSH port (default: 22)")
    username: str = Field("root", description="Username for SSH connection")
    timeout: int = Field(5, description="Connection timeout in seconds")

class SSHValidationRequest(BaseModel):
    """Request model for SSH validation endpoint"""
    connections: List[SSHConnectionTest] = Field(..., description="List of SSH connections to test")
    private_key: str = Field(..., description="SSH private key (PEM format)")
    private_key_password: Optional[str] = Field(None, description="Password for private key (if encrypted)")
    max_concurrent: int = Field(10, description="Maximum concurrent connections (default: 10, max: 50)")

class SSHConnectionResult(BaseModel):
    """Result for individual SSH connection test"""
    ip: str
    port: int
    username: str
    success: bool
    accessible: bool
    authentication_successful: bool
    tcp_response_time_ms: Optional[int] = None
    ssh_response_time_ms: Optional[int] = None
    error_message: Optional[str] = None
    timestamp: str

class SSHValidationResponse(BaseModel):
    """Response model for SSH validation endpoint"""
    success: bool
    message: str
    total_tests: int
    successful_connections: int
    failed_connections: int
    results: List[SSHConnectionResult]
    processing_time_ms: int

class ProofOfWorkRequest(BaseModel):
    """Request model for proof-of-work validation"""
    ip: str = Field(..., description="IP address of the machine to validate")
    port: int = Field(22, description="SSH port (default: 22)")
    username: str = Field("root", description="Username for SSH connection")
    private_key: str = Field(..., description="SSH private key (PEM format)")
    private_key_password: Optional[str] = Field(None, description="Password for private key (if encrypted)")
    timeout: int = Field(15, description="SSH timeout in seconds")

class ProofOfWorkResult(BaseModel):
    """Result model for proof-of-work validation"""
    ip: str
    port: int
    username: str
    success: bool
    qualified: bool
    tier: str  # "basic", "standard", "premium", "unqualified"
    system_info: str
    cpu_model: str
    cpu_cores: int
    cpu_speed_mhz: float
    threads_per_core: int
    ram_total_mb: int
    is_gpu_present: bool
    gpu_name: str
    gpu_memory_mb: int
    cpu_score: float
    gpu_score: float
    benchmark_score: float
    total_score: float
    qualification_details: Dict[str, Any]
    error_message: Optional[str] = None
    timestamp: str
    processing_time_ms: int

class ProofOfWorkResponse(BaseModel):
    """Response model for proof-of-work validation"""
    success: bool
    message: str
    result: Optional[ProofOfWorkResult] = None

class RemoteComputeSpecsRequest(BaseModel):
    """Request model for remote compute specs detection"""
    ip: str = Field(..., description="IP address of the remote machine")
    port: int = Field(22, description="SSH port (default: 22)")
    username: str = Field(..., description="Username for SSH connection")
    private_key: str = Field(..., description="SSH private key (PEM format)")
    private_key_password: Optional[str] = Field(None, description="Password for private key (if encrypted)")
    timeout: int = Field(30, description="SSH timeout in seconds")

class RemoteComputeSpecsResult(BaseModel):
    """Result model for remote compute specs detection"""
    ip: str
    port: int
    username: str
    success: bool
    compute_specs: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    timestamp: str
    processing_time_ms: int

class RemoteComputeSpecsResponse(BaseModel):
    """Response model for remote compute specs detection"""
    success: bool
    message: str
    result: Optional[RemoteComputeSpecsResult] = None

class RentalPortValidationRequest(BaseModel):
    """Request model for rental port validation"""
    ip: str = Field(..., description="IP address of the machine")
    port: int = Field(..., description="Port number to check (1-65535)")
    timeout: int = Field(5, description="Connection timeout in seconds (default: 5)")

class RentalPortValidationResult(BaseModel):
    """Result for port availability check"""
    ip: str
    port: int
    available: bool
    accessible: bool
    error_message: Optional[str] = None
    timestamp: str
    response_time_ms: Optional[int] = None

class RentalPortValidationResponse(BaseModel):
    """Response model for rental port validation"""
    success: bool
    message: str
    result: Optional[RentalPortValidationResult] = None

# ============================================================================
# Helper Functions
# ============================================================================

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
                raise ValueError("Failed to load private key. Check key format and password.")
    except Exception as e:
        logger.error(f"Error loading private key: {str(e)}")
        raise HTTPException(status_code=400, detail=f"Invalid private key: {str(e)}")

# ============================================================================
# SSH Validation Endpoint
# ============================================================================

@router.post("/validate/ssh", response_model=SSHValidationResponse)
async def validate_ssh(request: SSHValidationRequest):
    """
    Validate SSH connection to one or more machines
    
    This endpoint tests SSH connectivity and authentication using the provided
    private key. The private key is provided by the miner from the frontend UI.
    
    Features:
    - Concurrent connection testing (configurable limit)
    - TCP connectivity verification
    - SSH authentication testing
    - Basic command execution verification
    - Detailed timing metrics
    - Error handling and reporting
    """
    if not request.connections:
        return SSHValidationResponse(
            success=False,
            message="No connections provided to test",
            total_tests=0,
            successful_connections=0,
            failed_connections=0,
            results=[],
            processing_time_ms=0
        )
    
    # Load private key from request
    try:
        private_key = load_private_key_from_string(request.private_key, request.private_key_password)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to load private key: {str(e)}")
    
    start_time = datetime.datetime.utcnow()
    
    async def test_ssh_connection(connection: SSHConnectionTest) -> SSHConnectionResult:
        """Test a single SSH connection"""
        conn_start_time = datetime.datetime.utcnow()
        
        result = SSHConnectionResult(
            ip=connection.ip,
            port=connection.port,
            username=connection.username,
            success=False,
            accessible=False,
            authentication_successful=False,
            timestamp=conn_start_time.isoformat()
        )
        
        try:
            # Test TCP connectivity first
            tcp_start = datetime.datetime.utcnow()
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(connection.ip, connection.port),
                    timeout=connection.timeout
                )
                tcp_end = datetime.datetime.utcnow()
                result.tcp_response_time_ms = int((tcp_end - tcp_start).total_seconds() * 1000)
                result.accessible = True
                
                writer.close()
                await writer.wait_closed()
                
            except (ConnectionRefusedError, OSError) as e:
                result.error_message = f"TCP connection failed: {str(e)}"
                return result
            except asyncio.TimeoutError:
                result.error_message = "TCP connection timeout"
                return result
            
            # Test SSH connection and authentication
            ssh_start = datetime.datetime.utcnow()
            ssh_client = paramiko.SSHClient()
            ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            try:
                # Run SSH connection in executor to avoid blocking
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    lambda: ssh_client.connect(
                        hostname=connection.ip,
                        port=connection.port,
                        username=connection.username,
                        pkey=private_key,
                        timeout=connection.timeout,
                        banner_timeout=connection.timeout
                    )
                )
                
                ssh_end = datetime.datetime.utcnow()
                result.ssh_response_time_ms = int((ssh_end - ssh_start).total_seconds() * 1000)
                result.authentication_successful = True
                result.success = True
                
                # Test basic command execution
                stdin, stdout, stderr = ssh_client.exec_command('echo "test"', timeout=5)
                output = stdout.read().decode().strip()
                if output != "test":
                    result.error_message = "Command execution test failed"
                    result.success = False
                
            except paramiko.AuthenticationException:
                result.error_message = "SSH authentication failed - invalid credentials or key"
            except paramiko.SSHException as e:
                result.error_message = f"SSH protocol error: {str(e)}"
            except Exception as e:
                result.error_message = f"SSH connection error: {str(e)}"
            finally:
                ssh_client.close()
        
        except Exception as e:
            result.error_message = f"Unexpected error: {str(e)}"
            logger.error(f"Unexpected error testing SSH connection to {connection.ip}:{connection.port}: {str(e)}")
        
        return result
    
    try:
        logger.info(f"Starting SSH validation for {len(request.connections)} connections with max_concurrent={request.max_concurrent}")
        
        # Limit concurrent connections
        max_concurrent = min(request.max_concurrent, 50)
        semaphore = asyncio.Semaphore(max_concurrent)
        
        async def test_with_semaphore(connection: SSHConnectionTest) -> SSHConnectionResult:
            async with semaphore:
                return await test_ssh_connection(connection)
        
        # Create tasks for all connections
        tasks = [test_with_semaphore(conn) for conn in request.connections]
        
        # Execute all tasks concurrently
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # Handle any exceptions that occurred
        final_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(f"Error testing connection {i}: {str(result)}")
                conn = request.connections[i]
                error_result = SSHConnectionResult(
                    ip=conn.ip,
                    port=conn.port,
                    username=conn.username,
                    success=False,
                    accessible=False,
                    authentication_successful=False,
                    error_message=f"Test execution failed: {str(result)}",
                    timestamp=datetime.datetime.utcnow().isoformat()
                )
                final_results.append(error_result)
            else:
                final_results.append(result)
        
        end_time = datetime.datetime.utcnow()
        processing_time_ms = int((end_time - start_time).total_seconds() * 1000)
        
        # Count successful and failed connections
        successful_connections = sum(1 for result in final_results if result.success)
        failed_connections = len(final_results) - successful_connections
        
        logger.info(f"SSH validation completed: {successful_connections}/{len(final_results)} successful in {processing_time_ms}ms")
        
        return SSHValidationResponse(
            success=True,
            message=f"SSH validation completed: {successful_connections}/{len(final_results)} connections successful",
            total_tests=len(final_results),
            successful_connections=successful_connections,
            failed_connections=failed_connections,
            results=final_results,
            processing_time_ms=processing_time_ms
        )
        
    except Exception as e:
        end_time = datetime.datetime.utcnow()
        processing_time_ms = int((end_time - start_time).total_seconds() * 1000)
        
        logger.error(f"Error during SSH validation: {str(e)}", exc_info=True)
        return SSHValidationResponse(
            success=False,
            message=f"SSH validation failed: {str(e)}",
            total_tests=len(request.connections),
            successful_connections=0,
            failed_connections=len(request.connections),
            results=[],
            processing_time_ms=processing_time_ms
        )

# ============================================================================
# Proof of Work Validation Endpoint
# ============================================================================

@router.post("/validate/proof-of-work", response_model=ProofOfWorkResponse)
async def validate_proof_of_work(request: ProofOfWorkRequest):
    """
    Validate machine's proof-of-work capabilities through comprehensive cross-platform benchmarking
    
    This endpoint performs hardware analysis and benchmarking using the provided
    private key. The private key is provided by the miner from the frontend UI.
    
    **Hardware Detection:**
    - CPU model, cores, threads, frequency (cross-platform)
    - RAM capacity (cross-platform)
    - GPU presence and specifications (NVIDIA/AMD/Intel/Apple)
    - System information and OS detection
    
    **Performance Benchmarking:**
    - CPU performance scoring (0-1 scale)
    - GPU performance scoring (0-1 scale)  
    - Live CPU benchmark test (platform-optimized)
    - Combined total score
    """
    # Import proof-of-work validator from main.py
    # We'll need to create a version that accepts private key from request
    # For now, let's implement it here
    
    start_time = datetime.datetime.utcnow()
    
    # Load private key from request
    try:
        private_key = load_private_key_from_string(request.private_key, request.private_key_password)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to load private key: {str(e)}")
    
    # Import and use proof-of-work validator from main.py
    try:
        from services.miner_service.validators import ProofOfWorkValidatorWithKey
        
        # Create validator with private key from request
        validator = ProofOfWorkValidatorWithKey(private_key)
        
        # Create a proof-of-work request (adapting from our request)
        # We need to create a request object that matches what the validator expects
        import sys
        main_module = sys.modules.get('main') or sys.modules.get('__main__')
        if main_module and hasattr(main_module, 'ProofOfWorkRequest'):
            ProofOfWorkRequest = main_module.ProofOfWorkRequest
            pow_request = ProofOfWorkRequest(
                ip=request.ip,
                port=request.port,
                username=request.username,
                timeout=request.timeout
            )
            
            # Validate the machine
            result = await validator.validate_machine(pow_request, private_key)
            
            if result.success:
                tier_message = f"Machine qualified as '{result.tier}' tier" if result.qualified else "Machine does not meet minimum requirements"
                logger.info(f"Proof-of-work validation completed for {request.ip}: {tier_message} (score: {result.total_score})")
                
                return ProofOfWorkResponse(
                    success=True,
                    message=f"Proof-of-work validation completed: {tier_message}",
                    result=result
                )
            else:
                return ProofOfWorkResponse(
                    success=False,
                    message=f"Proof-of-work validation failed: {result.error_message}",
                    result=result
                )
        else:
            raise ImportError("Could not import ProofOfWorkRequest from main.py")
        
    except Exception as e:
        logger.error(f"Error during proof-of-work validation: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Proof-of-work validation failed: {str(e)}")

# ============================================================================
# Specs Detection Endpoint
# ============================================================================

@router.post("/detect/specs", response_model=RemoteComputeSpecsResponse)
async def detect_specs(request: RemoteComputeSpecsRequest):
    """
    Detect CPU/GPU/RAM/Storage specifications on a remote machine
    
    This endpoint:
    1. Connects to the remote machine via SSH using provided private key
    2. Runs the compute specs detection script
    3. Returns the detected specifications
    
    The private key is provided by the miner from the frontend UI.
    """
    start_time = datetime.datetime.utcnow()
    
    # Load private key from request
    try:
        private_key = load_private_key_from_string(request.private_key, request.private_key_password)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to load private key: {str(e)}")
    
    # Import and use specs detector from main.py
    try:
        from services.miner_service.validators import RemoteComputeSpecsDetectorWithKey, load_private_key_from_string
        
        # Create detector
        detector = RemoteComputeSpecsDetectorWithKey()
        
        # Detect specs using private key from request
        result = await detector.detect_remote_specs(request, private_key)
        
        # Calculate processing time
        end_time = datetime.datetime.utcnow()
        result.processing_time_ms = int((end_time - start_time).total_seconds() * 1000)
        
        if result.success:
            return RemoteComputeSpecsResponse(
                success=True,
                message=f"Successfully detected compute specs for {request.ip}",
                result=result
            )
        else:
            return RemoteComputeSpecsResponse(
                success=False,
                message=f"Failed to detect compute specs for {request.ip}: {result.error_message}",
                result=result
            )
        
    except Exception as e:
        logger.error(f"Error during specs detection: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Specs detection failed: {str(e)}")

# ============================================================================
# Rental Port Validation Endpoint
# ============================================================================

@router.post("/validate/rental-port", response_model=RentalPortValidationResponse)
async def validate_rental_port(request: RentalPortValidationRequest):
    """
    Check if a port is available on a remote machine for rental container use
    
    This endpoint:
    1. Validates the port number (must be in valid range 1-65535)
    2. Attempts to connect to the specified IP and port
    3. Determines if the port is available (not in use)
    4. Returns availability status and connection details
    
    Ports that are accessible but not listening are considered available.
    """
    start_time = datetime.datetime.utcnow()
    
    # Validate port number
    if not (1 <= request.port <= 65535):
        return RentalPortValidationResponse(
            success=False,
            message=f"Invalid port number: {request.port}. Port must be between 1 and 65535.",
            result=RentalPortValidationResult(
                ip=request.ip,
                port=request.port,
                available=False,
                accessible=False,
                error_message=f"Invalid port number: {request.port}",
                timestamp=datetime.datetime.utcnow().isoformat(),
                response_time_ms=0
            )
        )
    
    result = RentalPortValidationResult(
        ip=request.ip,
        port=request.port,
        available=False,
        accessible=False,
        timestamp=datetime.datetime.utcnow().isoformat()
    )
    
    try:
        # Attempt to connect to the port
        logger.info(f"Checking port availability for {request.ip}:{request.port}")
        
        # Use asyncio to check port with timeout
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(request.ip, request.port),
                timeout=request.timeout
            )
            
            # If connection succeeds, port is in use (not available)
            end_time = datetime.datetime.utcnow()
            response_time_ms = int((end_time - start_time).total_seconds() * 1000)
            
            writer.close()
            await writer.wait_closed()
            
            result.accessible = True
            result.available = False  # Port is in use
            result.response_time_ms = response_time_ms
            result.error_message = f"Port {request.port} is already in use on {request.ip}"
            
            logger.info(f"Port {request.port} on {request.ip} is in use (connection successful)")
            
            return RentalPortValidationResponse(
                success=True,
                message=f"Port {request.port} is not available (already in use)",
                result=result
            )
            
        except (ConnectionRefusedError, OSError):
            # Connection refused means port is not listening (available)
            end_time = datetime.datetime.utcnow()
            response_time_ms = int((end_time - start_time).total_seconds() * 1000)
            
            result.accessible = False
            result.available = True  # Port is available
            result.response_time_ms = response_time_ms
            
            logger.info(f"Port {request.port} on {request.ip} is available (connection refused)")
            
            return RentalPortValidationResponse(
                success=True,
                message=f"Port {request.port} is available on {request.ip}",
                result=result
            )
            
        except asyncio.TimeoutError:
            # Timeout could mean port is filtered/firewalled or not accessible
            end_time = datetime.datetime.utcnow()
            response_time_ms = int((end_time - start_time).total_seconds() * 1000)
            
            result.accessible = False
            result.available = False  # Cannot determine availability
            result.response_time_ms = response_time_ms
            result.error_message = f"Connection timeout - port may be filtered or not accessible"
            
            logger.warning(f"Port {request.port} on {request.ip} connection timeout")
            
            return RentalPortValidationResponse(
                success=False,
                message=f"Could not determine port availability: connection timeout",
                result=result
            )
            
    except Exception as e:
        end_time = datetime.datetime.utcnow()
        response_time_ms = int((end_time - start_time).total_seconds() * 1000)
        
        error_msg = str(e)
        logger.error(f"Error checking port availability for {request.ip}:{request.port}: {error_msg}")
        
        result.accessible = False
        result.available = False
        result.response_time_ms = response_time_ms
        result.error_message = error_msg
        
        return RentalPortValidationResponse(
            success=False,
            message=f"Error checking port availability: {error_msg}",
            result=result
        )

