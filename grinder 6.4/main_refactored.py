"""
Hybrid Price Chart Application - Refactored Version
Main entry point for the cryptocurrency price monitoring and charting application
"""

import sys
import logging

# Configure logging
logging.basicConfig(
    level=logging.WARNING,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Import main application
from ui.chart_gui import ChartGUI


def main():
    """Main application entry point"""
    try:
        # Launch GUI application
        app = ChartGUI()
        app.run()
    except KeyboardInterrupt:
        logger.info("Application interrupted by user")
        print("\nApplication interrupted by user")
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        print(f"Unexpected error: {e}")
    finally:
        logger.info("Application terminated")
        print("Application terminated")


if __name__ == "__main__":
    main()

