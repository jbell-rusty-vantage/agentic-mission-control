"""The exit's authority (10, 7.8 rule 4): one key and certificate for the installation, in PEM.

The shape is the one the pinned proxy library reads (mitmproxy 12.3.1,
`certs.CertStore.from_files`): an RSA private key, TraditionalOpenSSL PEM, followed by the
certificate, in one file. The installer (`./dev up` locally) writes it once, private as the secrets
key file is; the work process is given only the certificate (`MC_EXIT_AUTHORITY_CERT_FILE`). The
exit copies the file into a confdir of its own at start, under the name the library looks for.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from mitmproxy import certs
from mitmproxy.options import CONF_BASENAME


def check_authority(authority_file: Path) -> None:
    """Start-up check of 7.8 rule 7: the file parses as the library reads it."""
    raw = authority_file.read_bytes()
    certs.load_pem_private_key(raw, None)
    certs.Cert.from_pem(raw)


def make_confdir(authority_file: Path, confdir: Path) -> Path:
    """A confdir holding the authority under the library's name; the library writes nothing else."""
    confdir.mkdir(parents=True, exist_ok=True)
    target = confdir / f"{CONF_BASENAME}-ca.pem"
    shutil.copyfile(authority_file, target)
    if os.name == "posix":
        target.chmod(0o600)
    return confdir
