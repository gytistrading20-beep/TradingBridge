import unittest

from services.validation_pipeline import ValidationPipeline


class ValidationPipelineTests(unittest.TestCase):
    def test_invalid_session_times_fail_open(self):
        pipeline = ValidationPipeline()

        allowed = pipeline._session_allowed(
            {
                "session_filter_enabled": True,
                "session_start": "99:99",
                "session_end": "not-a-time",
                "session_timezone": "UTC",
            }
        )

        self.assertTrue(allowed)


if __name__ == "__main__":
    unittest.main()
