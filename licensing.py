import datetime

class LicenseManager:
    """
    Mock LicenseManager for Development and Debugging.
    Bypasses all checks and verification logic.
    """

    @staticmethod
    def get_hwid():
        """Returns a static dummy HWID for dev interface consistency."""
        return "DEV-DEBUG-HWID-0000"

    @staticmethod
    def check_license_status():
        """
        Always returns VALID status to unlock all application features.
        Format: (Status Code, Message)
        """
        return 'VALID', "DEV MODE, NO KEY REQUIRED"

    @staticmethod
    def verify_key_input(name, input_key):
        """
        Simulates key verification. Always returns a valid duration (9999 months).
        """
        return 9999

    @staticmethod
    def activate_license(name, key):
        """
        Simulates successful activation.
        Returns (Success, Duration in Months).
        """
        return True, 9999

    # Stub methods that might be called internally or for debug resets
    @staticmethod
    def _save_data(payload):
        return True

    @staticmethod
    def _load_data():
        return {"status": "ACTIVATED"}

    @staticmethod
    def _debug_reset(mode="TRIAL"):
        return True

# Export get_hwid at module level for compatibility with ui_dialogs.py imports
get_hwid = LicenseManager.get_hwid