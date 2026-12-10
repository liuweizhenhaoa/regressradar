import os
import re
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')


@dataclass
class Config:
    database_url: str = ''
    data_dir: Path = Path('.data')
    mode: str = 'local'
    run_worker: bool = True
    host: str = '127.0.0.1'
    # Historical local default / container-internal listener. The only supported
    # host entry is 8767 (compose maps host RADAR_PORT to this internal port).
    port: int = 8765
    allowed_hosts: tuple[str, ...] = LOOPBACK_HOSTS

    def __post_init__(self):
        self.data_dir = Path(self.data_dir).resolve()
        if self.mode not in ('local', 'standalone'):
            raise ValueError('RADAR_MODE must be local or standalone')
        # Local unauthenticated access cannot be expanded by deployment settings.
        self.allowed_hosts = LOOPBACK_HOSTS if self.mode == 'local' else tuple(
            host.strip().lower().rstrip('.') for host in self.allowed_hosts)
        if not self.allowed_hosts:
            raise ValueError('RADAR_ALLOWED_HOSTS must contain explicit hostnames or IP addresses')
        for host in self.allowed_hosts:
            try:
                ip_address(host)
            except ValueError:
                if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host):
                    raise ValueError('RADAR_ALLOWED_HOSTS does not accept URLs, ports or wildcards') from None
        if not self.database_url:
            self.database_url = 'sqlite:///' + str(self.data_dir / 'radar.db')
        if self.database_url.startswith('postgresql://'):
            self.database_url = self.database_url.replace('postgresql://', 'postgresql+psycopg://', 1)

    @property
    def database_kind(self) -> str:
        """Coarse storage label for the workspace banner; never exposes credentials or paths."""
        return 'postgresql' if self.database_url.startswith('postgresql') else 'sqlite'

    @classmethod
    def from_env(cls):
        mode = os.getenv('RADAR_MODE', 'local')
        return cls(database_url=os.getenv('DATABASE_URL', ''), data_dir=Path(os.getenv('RADAR_DATA_DIR', '.data')),
                   mode=mode, run_worker=os.getenv('RADAR_WORKER', '1' if mode == 'local' else '0') == '1',
                   host=os.getenv('RADAR_HOST', '127.0.0.1'), port=int(os.getenv('RADAR_PORT', '8765')),
                   allowed_hosts=tuple(os.getenv('RADAR_ALLOWED_HOSTS', ','.join(LOOPBACK_HOSTS)).split(',')))
