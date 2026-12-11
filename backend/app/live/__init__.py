"""Live (real-time) ingestion from registered, receive-only sensors.

* phones: the operator's own handset reports modem cell-info + its location (``cells``),
* SDR sensors at surveyed positions push power sweeps such as ``rtl_power`` output (``sweeps``),
* OpenCelliD's public API refreshes the reference tower list (``opencellid_api``).

Nothing here transmits, decodes traffic or touches subscriber identities.
"""
