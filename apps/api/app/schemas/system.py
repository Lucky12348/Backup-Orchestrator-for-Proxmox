
from pydantic import BaseModel



class AutoSyncRead(BaseModel):
    enabled: bool
    proxmox_triggered: bool
    pbs_triggered: bool
