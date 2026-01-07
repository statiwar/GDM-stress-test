#!/usr/bin/env python3
"""
GDM Display Stress Test Script for Jetson Devices
Usage: sudo python3 gdm_stress_test.py <number_of_iterations>
"""

import os
import sys
import subprocess
import time
import argparse
import glob
from datetime import datetime
from pathlib import Path


class GDMStressTest:
    def __init__(self, iterations, sleep_duration=5):
        self.iterations = iterations
        self.sleep_duration = sleep_duration
        self.timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.logs_dir = Path("./logs")
        self.logs_dir.mkdir(exist_ok=True)
        self.log_file = self.logs_dir / f"gdm_stress_test_{self.timestamp}.log"
        self.gdm_service = None
        self.success_count = 0
        self.fail_count = 0

    def log(self, message, level="INFO"):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] [{level}] {message}"
        print(log_entry)
        with open(self.log_file, "a") as f:
            f.write(log_entry + "\n")

    def check_root(self):
        if os.geteuid() != 0:
            print("Error: This script must be run as root (sudo)")
            sys.exit(1)

    def get_gdm_service(self):
        try:
            result = subprocess.run(
                ["systemctl", "list-unit-files"],
                capture_output=True,
                text=True
            )
            if "gdm3.service" in result.stdout:
                return "gdm3"
            elif "gdm.service" in result.stdout:
                return "gdm"
        except Exception as e:
            self.log(f"Error checking GDM service: {e}", "ERROR")
        return None

    def run_command(self, cmd):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30
            )
            return result.returncode == 0
        except subprocess.TimeoutExpired:
            self.log(f"Command timed out: {' '.join(cmd)}", "ERROR")
            return False
        except Exception as e:
            self.log(f"Command failed: {e}", "ERROR")
            return False

    def stop_gdm(self):
        self.log(f"Stopping {self.gdm_service}...")
        return self.run_command(["systemctl", "stop", self.gdm_service])

    def start_gdm(self):
        self.log(f"Starting {self.gdm_service}...")
        return self.run_command(["systemctl", "start", self.gdm_service])

    def check_display(self):
        time.sleep(2)
        try:
            result = subprocess.run(
                ["pgrep", "-x", "Xorg"],
                capture_output=True
            )
            if result.returncode == 0:
                return True
            result = subprocess.run(
                ["pgrep", "-x", "gnome-shell"],
                capture_output=True
            )
            return result.returncode == 0
        except Exception:
            return False

    def get_display_user(self):
        try:
            result = subprocess.run(
                ["who"],
                capture_output=True,
                text=True
            )
            for line in result.stdout.splitlines():
                if ":0" in line or "tty" in line:
                    return line.split()[0]
        except Exception:
            pass
        return None

    def capture_screenshot(self, iteration):
        screenshot_path = self.logs_dir / f"screenshot_iteration_{iteration}_{self.timestamp}.png"

        # Log available tools for debugging
        tools = ["gnome-screenshot", "scrot", "import", "grim"]
        available = [t for t in tools if self._command_exists(t)]
        self.log(f"Available screenshot tools: {available}")

        # Get X authority file for display access
        xauthority = self._find_xauthority()
        if xauthority:
            self.log(f"Found XAUTHORITY: {xauthority}")
        else:
            self.log("XAUTHORITY not found, screenshot may fail", "WARNING")

        screenshot_methods = [
            self._capture_with_gnome_screenshot,
            self._capture_with_scrot,
            self._capture_with_import,
            self._capture_with_grim,
        ]

        for method in screenshot_methods:
            if method(screenshot_path, xauthority):
                self.log(f"Screenshot captured: {screenshot_path}")
                return True

        self.log(f"Could not capture screenshot for iteration {iteration}", "WARNING")
        return False

    def _find_xauthority(self):
        """Find the XAUTHORITY file for the current X session."""
        # Method 1: Find from running Xorg process
        try:
            result = subprocess.run(
                ["bash", "-c", "ps aux | grep -i xorg | grep -v grep"],
                capture_output=True,
                text=True
            )
            if result.stdout:
                # Extract -auth argument from Xorg command line
                parts = result.stdout.split()
                for i, word in enumerate(parts):
                    if word == "-auth" and i + 1 < len(parts):
                        auth_file = parts[i + 1]
                        if os.path.exists(auth_file):
                            return auth_file
        except Exception:
            pass

        # Method 2: Check GDM auth directory
        try:
            gdm_auth_files = glob.glob("/run/user/*/gdm/Xauthority")
            if gdm_auth_files:
                return gdm_auth_files[0]

            # Also check var/run for gdm3
            gdm3_auth = glob.glob("/var/run/gdm3/auth-for-gdm-*/database")
            if gdm3_auth:
                return gdm3_auth[0]
        except Exception:
            pass

        # Method 3: Find from display user's home
        display_user = self.get_display_user()
        if display_user:
            try:
                result = subprocess.run(
                    ["getent", "passwd", display_user],
                    capture_output=True,
                    text=True
                )
                if result.returncode == 0:
                    home_dir = result.stdout.split(":")[5]
                    xauth_path = os.path.join(home_dir, ".Xauthority")
                    if os.path.exists(xauth_path):
                        return xauth_path
            except Exception:
                pass

        return None

    def _capture_with_gnome_screenshot(self, path, xauthority=None):
        if not self._command_exists("gnome-screenshot"):
            return False
        try:
            env = os.environ.copy()
            env["DISPLAY"] = ":0"
            if xauthority:
                env["XAUTHORITY"] = xauthority

            result = subprocess.run(
                ["gnome-screenshot", "-f", str(path)],
                capture_output=True,
                env=env,
                timeout=10
            )
            if result.returncode == 0 and path.exists():
                return True

            # Fallback: try with su if direct method fails
            display_user = self.get_display_user()
            if display_user:
                xauth_arg = f"XAUTHORITY={xauthority}" if xauthority else ""
                cmd = f"DISPLAY=:0 {xauth_arg} gnome-screenshot -f {path}"
                result = subprocess.run(
                    ["su", "-", display_user, "-c", cmd],
                    capture_output=True,
                    timeout=10
                )
                return result.returncode == 0 and path.exists()
        except Exception as e:
            self.log(f"gnome-screenshot error: {e}", "DEBUG")
        return False

    def _capture_with_scrot(self, path, xauthority=None):
        if not self._command_exists("scrot"):
            return False
        try:
            env = os.environ.copy()
            env["DISPLAY"] = ":0"
            if xauthority:
                env["XAUTHORITY"] = xauthority
            result = subprocess.run(
                ["scrot", str(path)],
                capture_output=True,
                env=env,
                timeout=10
            )
            return result.returncode == 0 and path.exists()
        except Exception as e:
            self.log(f"scrot error: {e}", "DEBUG")
        return False

    def _capture_with_import(self, path, xauthority=None):
        if not self._command_exists("import"):
            return False
        try:
            env = os.environ.copy()
            env["DISPLAY"] = ":0"
            if xauthority:
                env["XAUTHORITY"] = xauthority
            result = subprocess.run(
                ["import", "-window", "root", str(path)],
                capture_output=True,
                env=env,
                timeout=10
            )
            return result.returncode == 0 and path.exists()
        except Exception as e:
            self.log(f"import error: {e}", "DEBUG")
        return False

    def _capture_with_grim(self, path, xauthority=None):
        if not self._command_exists("grim"):
            return False
        try:
            result = subprocess.run(
                ["grim", str(path)],
                capture_output=True,
                timeout=10
            )
            return result.returncode == 0 and path.exists()
        except Exception as e:
            self.log(f"grim error: {e}", "DEBUG")
        return False

    def _command_exists(self, cmd):
        try:
            result = subprocess.run(
                ["which", cmd],
                capture_output=True
            )
            return result.returncode == 0
        except Exception:
            return False

    def run_iteration(self, iteration):
        self.log(f"--- Starting iteration {iteration} of {self.iterations} ---")

        if not self.stop_gdm():
            self.log(f"Failed to stop GDM in iteration {iteration}", "ERROR")
            self.fail_count += 1
            return False

        time.sleep(1)

        if not self.start_gdm():
            self.log(f"Failed to start GDM in iteration {iteration}", "ERROR")
            self.fail_count += 1
            return False

        self.log(f"Waiting {self.sleep_duration} seconds for display to restore...")
        time.sleep(self.sleep_duration)

        if self.check_display():
            self.log(f"Display restored successfully in iteration {iteration}")
            time.sleep(2)
            if self.capture_screenshot(iteration):
                self.success_count += 1
                return True
            else:
                self.fail_count += 1
                return False
        else:
            self.log(f"Display failed to restore in iteration {iteration}", "ERROR")
            self.fail_count += 1
            return False

    def run(self):
        self.check_root()

        self.gdm_service = self.get_gdm_service()
        if not self.gdm_service:
            print("Error: GDM service not found on this system")
            sys.exit(1)

        self.log("==========================================")
        self.log("GDM Display Stress Test Started")
        self.log(f"Iterations: {self.iterations}")
        self.log(f"GDM Service: {self.gdm_service}")
        self.log(f"Sleep between restarts: {self.sleep_duration}s")
        self.log(f"Logs directory: {self.logs_dir}")
        self.log("==========================================")

        for i in range(1, self.iterations + 1):
            self.run_iteration(i)

        self.log("")
        self.log("==========================================")
        self.log("GDM Display Stress Test Completed")
        self.log(f"Total iterations: {self.iterations}")
        self.log(f"Successful screenshots: {self.success_count}")
        self.log(f"Failed attempts: {self.fail_count}")
        self.log(f"Log file: {self.log_file}")
        self.log("==========================================")


def main():
    parser = argparse.ArgumentParser(
        description="GDM Display Stress Test for Jetson Devices"
    )
    parser.add_argument(
        "iterations",
        type=int,
        help="Number of GDM restart iterations"
    )
    parser.add_argument(
        "-s", "--sleep",
        type=int,
        default=5,
        help="Sleep duration after GDM restart (default: 5 seconds)"
    )

    args = parser.parse_args()

    if args.iterations < 1:
        print("Error: Iterations must be at least 1")
        sys.exit(1)

    tester = GDMStressTest(args.iterations, args.sleep)
    tester.run()


if __name__ == "__main__":
    main()
