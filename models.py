from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, validator

try:
    from dateutil import parser as dateutil_parser
except ImportError:
    dateutil_parser = None

class ResourceType(str, Enum):
    CPU = "CPU"
    GPU = "GPU"

class MinerStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"

class ValidationStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    BANNED = "banned"

class DeploymentStatus(str, Enum):
    """Deployment status of compute resources"""
    ACTIVE = "active"
    INACTIVE = "inactive"
    DEPLOYING = "deploying"
    FAILED = "failed"
    MAINTENANCE = "maintenance"
    RETIRED = "retired"

class NetworkConfig(BaseModel):
    """Network configuration for a compute resource"""
    internal_ip: str = Field(..., description="Internal IP address")
    ssh: str = Field(..., description="SSH connection string (format: ssh://username@host:port)")
    open_ports: List[str] = Field(default_factory=list, description="List of open ports")
    auth_type: str = Field("password", description="Authentication type: 'password' or 'public_key'")
    password: Optional[str] = Field(None, description="SSH password (required if auth_type is 'password')")
    username: Optional[str] = Field("root", description="SSH username")

    @validator('ssh')
    def validate_ssh_format(cls, v):
        if not v.startswith('ssh://'):
            raise ValueError("SSH connection string must start with 'ssh://'")
        return v
    
    @validator('auth_type')
    def validate_auth_type(cls, v):
        if v not in ['password', 'public_key']:
            raise ValueError("Authentication type must be either 'password' or 'public_key'")
        return v

class StorageSpec(BaseModel):
    """Storage specifications"""
    type: str = Field(..., description="Storage type (NVME, SSD, HDD)")
    capacity: str = Field(..., description="Storage capacity (e.g., '500GB', '2TB')")
    read_speed: Optional[str] = Field(None, description="Storage read speed")
    write_speed: Optional[str] = Field(None, description="Storage write speed")

    @validator('type')
    def validate_storage_type(cls, v):
        valid_types = {'NVME', 'SSD', 'HDD'}
        if v.upper() not in valid_types:
            raise ValueError(f"Storage type must be one of {valid_types}")
        return v.upper()

class CPUSpec(BaseModel):
    """CPU specifications"""
    model_name: str = Field(..., description="CPU model name")
    total_cores: int = Field(..., description="Total number of CPU cores")
    threads_per_core: int = Field(..., description="Number of threads per core")
    clock_speed: str = Field(..., description="CPU clock speed")
    architecture: str = Field(..., description="CPU architecture (e.g., x86_64, ARM)")

class GPUSpec(BaseModel):
    """GPU specifications"""
    model_name: str = Field(..., description="GPU model name")
    memory: str = Field(..., description="GPU memory size")
    cuda_cores: Optional[int] = Field(None, description="Number of CUDA cores")
    tensor_cores: Optional[int] = Field(None, description="Number of tensor cores")
    clock_speed: Optional[str] = Field(None, description="GPU clock speed")

class ComputeResource(BaseModel):
    """Compute resource model"""
    id: Optional[str] = Field(None, description="Unique identifier (auto-generated if not provided)")
    resource_type: ResourceType = Field(..., description="Type of resource (CPU or GPU)")
    location: str = Field(..., description="Physical location of the resource")
    network: NetworkConfig = Field(..., description="Network configuration")
    hourly_price: float = Field(..., description="Hourly price for the resource")
    ram: str = Field(..., description="RAM specification (e.g., '16GB')")
    storage: StorageSpec = Field(..., description="Storage specifications")
    
    # Simple count fields for easy identification
    cpu_count: Optional[int] = Field(None, description="Number of physical CPU units/processors")
    gpu_count: Optional[int] = Field(None, description="Number of physical GPU units")
    
    # Detailed specifications
    cpu_specs: Optional[CPUSpec] = Field(None, description="CPU specifications (required if resource_type is CPU)")
    gpu_specs: Optional[GPUSpec] = Field(None, description="GPU specifications (required if resource_type is GPU)")
    is_active: bool = Field(True, description="Whether the resource is currently active")
    validation_status: ValidationStatus = Field(ValidationStatus.PENDING, description="Validation status of the compute resource")
    deployment_status: DeploymentStatus = Field(DeploymentStatus.INACTIVE, description="Deployment status of the compute resource")

    @validator('hourly_price')
    def validate_price(cls, v):
        if v < 0:
            raise ValueError("Price cannot be negative")
        return v
    
    @validator('cpu_count')
    def validate_cpu_count(cls, v):
        if v is not None and v < 0:
            raise ValueError("CPU count cannot be negative")
        return v
    
    @validator('gpu_count')
    def validate_gpu_count(cls, v):
        if v is not None and v < 0:
            raise ValueError("GPU count cannot be negative")
        return v
    
    @validator('cpu_specs')
    def validate_cpu_specs(cls, v, values):
        if values.get('resource_type') == ResourceType.CPU and v is None:
            raise ValueError("CPU specifications are required for CPU resources")
        return v
    
    @validator('gpu_specs')
    def validate_gpu_specs(cls, v, values):
        if values.get('resource_type') == ResourceType.GPU and v is None:
            raise ValueError("GPU specifications are required for GPU resources")
        return v

class Miner(BaseModel):
    """Miner model representing a compute provider"""
    id: Optional[str] = Field(None, description="Unique identifier (auto-generated if not provided)")
    name: str = Field(..., description="Miner name")
    location: str = Field(..., description="Miner location (e.g., country or region)")
    description: Optional[str] = Field(None, description="Miner description")
    compute_resources: List[ComputeResource] = Field(default_factory=list, description="Compute resources available")
    status: MinerStatus = Field(default=MinerStatus.PENDING, description="Approval status")
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    
    # System information
    os_name: Optional[str] = Field(None, description="Operating system name")
    os_version: Optional[str] = Field(None, description="Operating system version")
    manufacturer: Optional[str] = Field(None, description="Hardware manufacturer")
    product_id: Optional[str] = Field(None, description="System product ID")

class BittensorNetwork(BaseModel):
    """Bittensor network information"""
    subnet_uid: int = Field(..., description="Unique identifier for the subnet")
    hotkey: str = Field(..., description="Bittensor hotkey address")
    coldkey: str = Field(..., description="Bittensor coldkey address")
    registration_block: Optional[int] = Field(None, description="Block number when registered")
    stake: float = Field(default=0.0, description="Total stake")
    registration_time: Optional[datetime] = Field(None, description="Registration timestamp")
    stake_from_hotkey: Optional[float] = Field(None, description="Stake from hotkey")

    @validator('registration_time', pre=True)
    def parse_registration_time(cls, v):
        """Parse registration_time from various datetime formats"""
        if v is None:
            return None
        if isinstance(v, datetime):
            return v
        if isinstance(v, str):
            # Try to parse different datetime formats
            try:
                # First try ISO format
                return datetime.fromisoformat(v.replace('Z', '+00:00'))
            except ValueError:
                pass
            
            # Try dateutil parser if available (handles human-readable formats)
            if dateutil_parser:
                try:
                    return dateutil_parser.parse(v)
                except (ValueError, TypeError):
                    pass
            
            # Try common Firebase format: "April 24, 2024 at 09:00:00 AM UTC+3"
            try:
                # Remove timezone info and parse
                clean_str = v.replace(' UTC+3', '').replace(' UTC', '')
                if ' at ' in clean_str:
                    clean_str = clean_str.replace(' at ', ' ')
                return datetime.strptime(clean_str, "%B %d, %Y %I:%M:%S %p")
            except ValueError:
                pass
            
            # If all parsing fails, return None
            return None
        
        # If not string or datetime, return None
        return None

class BittensorMetrics(BaseModel):
    """Bittensor performance metrics"""
    total_stake: float = Field(default=0.0, description="Total stake in the network")
    dividends: float = Field(default=0.0, description="Earned dividends")
    incentive: float = Field(default=0.0, description="Current incentive level")
    validator_trust: float = Field(default=0.0, description="Trust score from validators")
    total_processed_requests: int = Field(default=0, description="Total processed network requests")
    performance_score: float = Field(default=0.0, description="Overall network performance score")
    rank: Optional[int] = Field(None, description="Miner's current network rank")

class BittensorMiner(BaseModel):
    """Bittensor miner registration model"""
    miner_id: str = Field(..., description="Reference to the base miner ID")
    network_info: BittensorNetwork = Field(..., description="Bittensor network information")
    registration_time: datetime = Field(default_factory=datetime.utcnow)
    last_updated: datetime = Field(default_factory=datetime.utcnow)
    metrics: Optional[BittensorMetrics] = Field(None, description="Performance metrics")
    settings: Dict[str, Any] = Field(default_factory=dict, description="Custom settings")
    miner_uid: Optional[int] = Field(None, description="Miner's UID in Bittensor network")

    @validator('registration_time', pre=True)
    def parse_registration_time(cls, v):
        """Parse registration_time from various datetime formats"""
        if isinstance(v, datetime):
            return v
        if isinstance(v, str):
            # Try to parse different datetime formats
            try:
                # First try ISO format
                return datetime.fromisoformat(v.replace('Z', '+00:00'))
            except ValueError:
                pass
            
            # Try dateutil parser if available (handles human-readable formats)
            if dateutil_parser:
                try:
                    return dateutil_parser.parse(v)
                except (ValueError, TypeError):
                    pass
            
            # Try common Firebase format: "April 24, 2024 at 09:00:00 AM UTC+3"
            try:
                # Remove timezone info and parse
                clean_str = v.replace(' UTC+3', '').replace(' UTC', '')
                if ' at ' in clean_str:
                    clean_str = clean_str.replace(' at ', ' ')
                return datetime.strptime(clean_str, "%B %d, %Y %I:%M:%S %p")
            except ValueError:
                pass
            
            # If all parsing fails, return current time as fallback
            return datetime.utcnow()
        
        # If not string or datetime, return current time as fallback
        return datetime.utcnow()

    @validator('last_updated', pre=True)
    def parse_last_updated(cls, v):
        """Parse last_updated from various datetime formats"""
        if isinstance(v, datetime):
            return v
        if isinstance(v, str):
            # Try to parse different datetime formats
            try:
                # First try ISO format
                return datetime.fromisoformat(v.replace('Z', '+00:00'))
            except ValueError:
                pass
            
            # Try dateutil parser if available (handles human-readable formats)
            if dateutil_parser:
                try:
                    return dateutil_parser.parse(v)
                except (ValueError, TypeError):
                    pass
            
            # Try common Firebase format: "April 24, 2024 at 09:00:00 AM UTC+3"
            try:
                # Remove timezone info and parse
                clean_str = v.replace(' UTC+3', '').replace(' UTC', '')
                if ' at ' in clean_str:
                    clean_str = clean_str.replace(' at ', ' ')
                return datetime.strptime(clean_str, "%B %d, %Y %I:%M:%S %p")
            except ValueError:
                pass
            
            # If all parsing fails, return current time as fallback
            return datetime.utcnow()
        
        # If not string or datetime, return current time as fallback
        return datetime.utcnow()

# Request and Response models for registration
class MinerRegistrationRequest(BaseModel):
    """Request model for registering a new miner"""
    name: str = Field(..., description="Miner name/username")
    location: str = Field(..., description="Miner location")
    description: Optional[str] = Field(None, description="Miner description")
    compute_resources: List[ComputeResource] = Field(..., description="Compute resources available")
    password: str = Field(..., description="Password for miner authentication", min_length=6)
    
    # System information (optional)
    os_name: Optional[str] = Field(None, description="Operating system name")
    os_version: Optional[str] = Field(None, description="Operating system version")
    manufacturer: Optional[str] = Field(None, description="Hardware manufacturer")
    product_id: Optional[str] = Field(None, description="System product ID")

class BittensorRegistrationRequest(BaseModel):
    """Request model for registering a miner with Bittensor"""
    miner_id: str = Field(..., description="ID of the existing miner")
    subnet_uid: int = Field(..., description="Subnet unique identifier")
    hotkey: str = Field(..., description="Bittensor hotkey address")
    coldkey: str = Field(..., description="Bittensor coldkey address")
    miner_uid: Optional[int] = Field(None, description="Miner's UID in the Bittensor network")

class UnifiedRegistrationRequest(BaseModel):
    """Combined request model for registering a miner with Bittensor in one step"""
    # Miner details
    name: str = Field(..., description="Miner name")
    location: str = Field(..., description="Miner location")
    description: Optional[str] = Field(None, description="Miner description")
    compute_resources: List[ComputeResource] = Field(..., description="Compute resources available")
    
    # System information
    os_name: Optional[str] = Field(None, description="Operating system name")
    os_version: Optional[str] = Field(None, description="Operating system version")
    manufacturer: Optional[str] = Field(None, description="Hardware manufacturer")
    product_id: Optional[str] = Field(None, description="System product ID")
    
    # Bittensor details
    subnet_uid: int = Field(..., description="Subnet unique identifier")
    hotkey: str = Field(..., description="Bittensor hotkey address")
    coldkey: str = Field(..., description="Bittensor coldkey address")
    miner_uid: Optional[int] = Field(None, description="Miner's UID in the Bittensor network")

class MinerRegistrationResponse(BaseModel):
    """Response for miner registration"""
    success: bool = Field(..., description="Registration success status")
    message: str = Field(..., description="Status message")
    miner_id: str = Field(..., description="Generated miner ID")
    compute_resource_ids: List[str] = Field(default_factory=list, description="Generated compute resource IDs")
    miner_name: Optional[str] = Field(None, description="Registered miner name")
    server_public_key: Optional[str] = Field(None, description="Server's public key if using key authentication")

class BittensorRegistrationResponse(BaseModel):
    """Response for Bittensor registration"""
    success: bool = Field(..., description="Registration success status")
    message: str = Field(..., description="Status message")
    miner_id: str = Field(..., description="Miner ID")
    bittensor_details: Optional[BittensorMiner] = Field(None, description="Bittensor registration details if successful")

class UnifiedRegistrationResponse(BaseModel):
    """Combined response for unified registration"""
    success: bool = Field(..., description="Overall registration success")
    message: str = Field(..., description="Status message")
    miner_id: str = Field(..., description="Generated miner ID")
    compute_resource_ids: List[str] = Field(default_factory=list, description="Generated compute resource IDs")
    
    # Miner registration details
    miner_registered: bool = Field(..., description="Whether miner registration was successful")
    miner_message: str = Field(..., description="Miner registration status message")
    
    # Bittensor registration details
    bittensor_registered: bool = Field(..., description="Whether Bittensor registration was successful")
    bittensor_message: str = Field(..., description="Bittensor registration status message")
    bittensor_details: Optional[BittensorMiner] = Field(None, description="Bittensor registration details if successful")
    
    server_public_key: Optional[str] = Field(None, description="Server's public key if using key authentication")
    created_at: datetime = Field(default_factory=datetime.utcnow)

class ComputeResourceUpdate(BaseModel):
    """Model for updating individual compute resource fields"""
    id: Optional[str] = Field(None, description="ID of the compute resource to update")
    resource_type: Optional[ResourceType] = Field(None, description="Type of resource (CPU or GPU)")
    location: Optional[str] = Field(None, description="Physical location of the resource")
    network: Optional[NetworkConfig] = Field(None, description="Network configuration")
    hourly_price: Optional[float] = Field(None, description="Hourly price for the resource")
    ram: Optional[str] = Field(None, description="RAM specification (e.g., '16GB')")
    storage: Optional[StorageSpec] = Field(None, description="Storage specifications")
    
    # Simple count fields for easy identification
    cpu_count: Optional[int] = Field(None, description="Number of physical CPU units/processors")
    gpu_count: Optional[int] = Field(None, description="Number of physical GPU units")
    
    # Detailed specifications
    cpu_specs: Optional[CPUSpec] = Field(None, description="CPU specifications")
    gpu_specs: Optional[GPUSpec] = Field(None, description="GPU specifications")
    is_active: Optional[bool] = Field(None, description="Whether the resource is currently active")
    validation_status: Optional[ValidationStatus] = Field(None, description="Updated validation status of the compute resource")
    deployment_status: Optional[DeploymentStatus] = Field(None, description="Updated deployment status of the compute resource")

class MinerUpdateRequest(BaseModel):
    """Request model for updating miner details across collections"""
    # Miner basic information updates
    name: Optional[str] = Field(None, description="Updated miner name")
    location: Optional[str] = Field(None, description="Updated miner location")
    description: Optional[str] = Field(None, description="Updated miner description")
    status: Optional[MinerStatus] = Field(None, description="Updated miner status")
    reason: Optional[str] = Field(None, description="Reason for status change or update")
    
    # System information updates
    os_name: Optional[str] = Field(None, description="Updated operating system name")
    os_version: Optional[str] = Field(None, description="Updated operating system version")
    manufacturer: Optional[str] = Field(None, description="Updated hardware manufacturer")
    product_id: Optional[str] = Field(None, description="Updated system product ID")
    api_endpoint: Optional[str] = Field(None, description="Updated miner API endpoint")
    
    # Compute resources updates
    compute_resources: Optional[List[ComputeResource]] = Field(None, description="Updated compute resources (full replacement)")
    compute_resource_updates: Optional[List[ComputeResourceUpdate]] = Field(None, description="Partial updates to specific compute resources")
    
    # Bittensor information updates
    bittensor_updates: Optional[Dict[str, Any]] = Field(None, description="Bittensor-specific updates")
    subnet_uid: Optional[int] = Field(None, description="Updated subnet UID")
    hotkey: Optional[str] = Field(None, description="Updated Bittensor hotkey")
    coldkey: Optional[str] = Field(None, description="Updated Bittensor coldkey")
    miner_uid: Optional[int] = Field(None, description="Updated miner UID in Bittensor network")
    
    # Bittensor metrics updates
    bittensor_metrics: Optional[BittensorMetrics] = Field(None, description="Updated Bittensor metrics")
    bittensor_settings: Optional[Dict[str, Any]] = Field(None, description="Updated Bittensor settings")
    
    # Force update flags
    force_compute_resources_update: Optional[bool] = Field(False, description="Force update compute resources even if no changes detected")
    force_bittensor_update: Optional[bool] = Field(False, description="Force update Bittensor info even if no changes detected")

class MinerUpdateResponse(BaseModel):
    """Response model for miner update operations"""
    success: bool = Field(..., description="Update operation success status")
    message: str = Field(..., description="Update operation status message")
    miner_id: str = Field(..., description="ID of the updated miner")
    
    # Update details for each collection
    miner_updated: bool = Field(..., description="Whether miner collection was updated")
    compute_resources_updated: List[str] = Field(default_factory=list, description="IDs of updated compute resources")
    bittensor_updated: bool = Field(False, description="Whether Bittensor collection was updated")
    
    # Detailed messages for each collection
    miner_message: Optional[str] = Field(None, description="Miner update status message")
    compute_resources_message: Optional[str] = Field(None, description="Compute resources update status message")
    bittensor_message: Optional[str] = Field(None, description="Bittensor update status message")
    
    # Updated miner data
    updated_miner_data: Optional[Dict[str, Any]] = Field(None, description="Complete updated miner details including compute resources and Bittensor info")
    
    updated_at: datetime = Field(default_factory=datetime.utcnow, description="Timestamp of the update")

class BaseMinerRegistrationRequest(BaseModel):
    """Request model for registering a new miner without initial compute resources"""
    name: str = Field(..., description="Miner name/username")
    location: str = Field(..., description="Miner location")
    description: Optional[str] = Field(None, description="Miner description")
    password: str = Field(..., description="Password for miner authentication", min_length=6)
    
    # System information (optional)
    os_name: Optional[str] = Field(None, description="Operating system name")
    os_version: Optional[str] = Field(None, description="Operating system version")
    manufacturer: Optional[str] = Field(None, description="Hardware manufacturer")
    product_id: Optional[str] = Field(None, description="System product ID")

class BaseMinerRegistrationResponse(BaseModel):
    """Response for base miner registration"""
    success: bool = Field(..., description="Registration success status")
    message: str = Field(..., description="Status message")
    miner_id: str = Field(..., description="Generated miner ID")
    miner_name: Optional[str] = Field(None, description="Registered miner name")
    server_public_key: Optional[str] = Field(None, description="Server's public key if using key authentication")

class AddComputeResourcesRequest(BaseModel):
    """Request model for adding compute resources to an existing miner"""
    compute_resources: List[ComputeResource] = Field(..., description="List of compute resources to add")

class AddComputeResourcesResponse(BaseModel):
    """Response for adding compute resources to a miner"""
    success: bool = Field(..., description="Operation success status")
    message: str = Field(..., description="Status message")
    miner_id: str = Field(..., description="Miner ID")
    added_compute_resource_ids: List[str] = Field(default_factory=list, description="IDs of the newly added compute resources") 