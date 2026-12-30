"""balm.anchor — blockchain anchoring of the BALM audit chain (CONTRACT §8, ERRATA E2).

Modules:
  merkle       RFC 6962 §2.1 Merkle Tree Hash + §2.1.1 inclusion paths
               (verifier per RFC 9162 §2.1.3.2)
  payload      45-byte OP_RETURN anchor payload
  bsvtx        BSV anchor transaction build/sign/serialize (bsv-sdk)
  broadcast    injected transports (ARC primary, WhatsOnChain fallback)
  keys         anchor key file handling (0400 WIF)
  service      run_once(): merkle over new audit rows, record anchor, broadcast
  cli          keygen / run-once / verify
  verify_proof standalone stdlib-only offline proof verifier
"""
__version__ = "1.0.0"
