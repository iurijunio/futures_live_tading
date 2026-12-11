class StorageError(RuntimeError):
    """Base error for the bar storage engine."""


class InstanceLockedError(StorageError):
    """Another bar_store instance already holds the data folder."""


class StorageMigrationError(StorageError):
    """The stored generation cannot be migrated to the supported version."""


class SimulatedCrashError(StorageError):
    """Test hook that stops a commit before the manifest switch."""
