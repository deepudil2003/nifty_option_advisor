import subprocess
import sys
from pathlib import Path

TASK_NAME = "NiftyFreeReversalTelegram_0915"
DEFAULT_PYTHON = sys.executable
DEFAULT_SCRIPT = r"C:\Users\DELL\projects\nifty_option_advisor\oi_monitor.py"

def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"schtasks command failed: {' '.join(cmd)}\n"
            f"stdout: {res.stdout}\nstderr: {res.stderr}"
        )

def install_task():
    # Use XML payload pattern to ensure proper working directory and execution environment
    xml_content = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Nifty Free Reversal Telegram Alert Monitor</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T09:15:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnTerminate>true</StopOnTerminate>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunAlways>true</RunAlways>
    <WakeToRun>true</WakeToRun>
  </Settings>
  <Actions>
    <Exec>
      <Command>"{DEFAULT_PYTHON}"</Command>
      <Arguments>"{DEFAULT_SCRIPT}"</Arguments>
      <WorkingDirectory>C:\\Users\\DELL\\projects\\nifty_option_advisor</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    xml_path = Path("C:/Users/DELL/projects/nifty_option_advisor/task_temp.xml")
    xml_path.write_text(xml_content, encoding="utf-16")

    cmd = ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"]
    _run(cmd)
    if xml_path.exists():
        xml_path.unlink()
    print(f"Successfully installed background auto-sender task: {TASK_NAME} (Fires daily at 09:15 AM with WakeToRun)")

if __name__ == "__main__":
    install_task()
