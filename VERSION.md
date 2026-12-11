# v2026.12.11_05

- Validation release for SetupUI live update progress.
- No functional changes.
- Update Engine remains at v0.5.8.

# v2026.12.11_04

- Update Engine v0.5.8.
- Live update progress in SetupUI.
- Prevent duplicate update requests.
- Automatically reconnect after SetupUI restart.
- Persist the final update worker result.
- Display runtime refresh and configuration upload results.
- German and English update status messages.

# v2026.12.11_03

- Update Engine v0.5.7.
- Automatically refresh the independent updater after a committed update.
- Validate the new runtime before atomic activation.
- Preserve the previous runtime as a backup.
- Retain the working updater during library rollback.
- Upload camera configuration after update completion.

Version history
----------------

# v2026.12.11_02

- Regenerate and upload camera configuration after bootstrap.
- Upload the current configuration after successful updates and rollbacks.
- Configuration upload failures do not revert successful software updates.
- Corrected the installation-enabled status of the update engine.

# v2026.12.11_01

- Introduced AllSkyKamera Update Engine v0.5.6.
- Added controlled library updates from GitHub.
- Added preflight checks and update planning.
- Added verified software backups and automatic rollback.
- Added independent update runtime and recovery.
- Added local update history.
- Integrated the update engine into SetupUI.
- Added process coordination for library cron jobs.
- Added retry handling for Nightly uploads deferred during maintenance.
- Added camera Healthness diagnostics and server reporting.
- Added sensor health monitoring.
- Added configuration migration for existing installations.
- Added shared cron command generation for TJ and INDI cameras.
- Added updater bootstrap for existing and new installations.

## Existing installations

Run once as the camera user:

    cd ~/AllSkyKamera
    git pull --ff-only
    python3 -m updater.bootstrap --apply

Future updates can be started from SetupUI or:

    ./upgrade.sh --apply

# v2026.11.02_01

- Increased HTTP connect timeout for TJ-Allsky nightly uploads from 120 to 600 seconds.
- Increased HTTP connect timeout for INDI-AllSky nightly uploads from 120 to 600 seconds.
- Improves reliability of large video uploads on slow or heavily utilized upstream connections.
- HTTP read timeout remains unchanged at 600 seconds.
- No changes to video processing, upload formats, retry logic, jitter or cron schedules.

# v2026.10.31_01

- Added structured JSONL diagnostics for TJ-Allsky nightly uploads.
- Added structured JSONL diagnostics for INDI-Allsky nightly uploads.
- Logs include camera ID, library version, recording date and run ID.
- Added millisecond-accurate HTTP upload timing and status reporting.
- Added diagnostic information for assets, upload attempts and errors.
- Added automatic HTTPS diagnostic log upload via raspi_status.
- Logs are stored in camera-specific directories on the AllSkyKamera server.
- Local logs are deleted only after successful server confirmation and checksum verification.
- Added local queue handling to prevent uncontrolled storage growth.
- No changes to nightly upload timeouts, video processing, retry logic or cron schedules.

# v2026.10.23_02

- Centralized API URL handling for TJ-Allsky and INDI-Allsky image uploads.
- Centralized API URL handling for TJ-Allsky and INDI-Allsky nightly uploads.
- All four upload modules now derive their API endpoint from `ASKsecret.py` (`API_URL`).
- Removed dependency on fixed server addresses for API URL resolution.
- No changes to image processing, upload formats, retry logic or jitter.

# v2026.10.23_01
- sending config data files with API

# v2026.10.18_01
- Bugfix in Offset-Variable handling for setup.sh fixed

# v2026.10.15_01
- Update TJ-Intercae upload with support for older TJ-Interface-Versions

# v2026.10.14_01
- TJ-Interface only: META data for current image.jpog will be send to server

# v2026.03.23_01
- BETA: WebUI in Library integrated

# v2026.03.23_01
- Multisensor handling for BME280 integrated
- BME280 now supports two sensors
- setup.sh adapted with selection for 1 or 2 BME280 sensors
- Configuration transfer with multi-BME280 handling
- Multi-Sensor-Handlinhg for DHT22 with setup etc. - similar to BME280

# v2026.03.17_01
- Rebuild the Upload management and split this to INDI and TJ

# v2026.03.11_01 & 02 & v2026.03.12_01
- Change the image upload completly
  - reduce the scaling of the image
  - 3 images are uploaded FullHD, Mobile, Thumb to handle the website faster
- Change the manual upload to the new HTTPS API
  - keogram gets also a thumb, mobile and fullhd version
  - startrail gets also a thumb, mobile and fullhd version
  - video is reduced to FullHD and gets a thumb for the website
  
# v2026.02.03_01 (02)
- Bugfix in KP-INDEX (wenn KPIndex is true and Overlay was False, he didnt send the data to the database)
- More (all) settings from TJ-Interface (without remoteserversettings and other personel settings)
- Integrate the upload also for INDI-AllSky
- with small Bugfixes at INDI-Allsky

# v2026.01.30_01
- Integrate the copy of TJ-Interface settings to the server
- Local Time and timezone is integrated into config.json
- No-Jitter Option by upload config

# v2026.01.26_01

- repair config upload with long and lat
- Integrate cronjobs into config.json
- Integrate --no-jitter for config upload script, manual call: python3 -m scripts.upload_config_json --no-jitter

# v2026.01.24_01
- simple Bugfix at image_upload for Python Version 3.7

# v2026.01.20_01
- integrate image uploads with timestamp e.g. images from 19.1.2026 22:00 - 20.01.2026 02:00
  - call is: cd ~/AllSkyKamera && python3 -m scripts.run_tmpimages_upload 20260119 17:00 18:00


# v2026.01.14_01

- integrate jitter for stable upload into nightly upload
- more checks inside the upload scripts for nightly upload

# v2025.12.21_01

- integrate jitter for stable ftp upload into image_upload
- integrate jitter for stable ftp upload into upload_config
- integrate sending status to the database for image upload and config upload

# v2025.12.18_2

- delete special characters from upload scripts
- integrate webm timelapse extension into upload scripts (recommended is MP4)
- Installation with INDI path definition to change when the user has installed INDI at another position

# v2025.12.17_01

- Installation is running also on OS TRIXIE (tested with INDI-Interface)

# v2025.12.16_02

- INDI-Allsky-Integration - AllSky-Cameras with the software INDI-Allsky can now integrated into the network
- Prepare upload for INDI cameras (timelapse, startrail, keogram and current actual figure)
- Integrate the upload for startrail-timelapse (only for INDI)
- Prepare install.sh and setup.sh 

# v2025.12.12_01

- Integrate Sensor HTU21/GY-21/SHT21 into library
- Integrate Sensor SHT3x (SHT30, SHT31, SHT35) into library
- Offset variables for BME280 - Temp, Hum and Press - Dewpoint will calculated with   
  offset calculated values
- 

# v2025.12.09_01

- Easier Installation with first parameters (after installation running the setup.sh)
- Testing Script implemented for all sensors (DIR: tests/all_sensors_test.py)
- Implement manual upload for older data (Timelapse, Keogram, Startrial) (call: python3 -m scripts.run_manual_upload 20251201)
- setup.sh GUI Interface (Command line) implemented
- Integrate a cpu_heater script (as test) to run processes at the RPi with 25,50,75,100% for a specific time (seconds) (DIR: tests)
- Integrate into the raspi_status also the cmera temperature - if it possible to read this out from TJ-Interface

# v2025.10.19_02

- DHT11 und DHT22 eingebaut
- Upload-Pruefung geaendert - Dateien werden erst hochgeladen, wenn die Bearbeitung fertig ist
- sensor-config.sh angepasst an DHT11 und DHT22
- TSL-Sensor mit Gain und Exposure erweitert. Wird autoamtisch ermittelt
  
# v2025.10.12_01:

## Neue Funktionen

Hier eine uebersicht ueber die neuen Funktionen

### Allgemeines
- die Versionsnummer wird nun mit auf den Server uebertragen und auf der Webseite bei den einzelnen Kameras angezeigt
- die config.py wird auf den Server uebertragen (einfacheres Debugging - kann nicht von aussen eingesehen werden)
- Einbau der Steuerung des MLX90614 Sensors in die Bibliothek (Aktivierung ueber sensor_config.sh)
- Einbu des Testskripts fuer mlx90614 unter ~/AllSkyKamera/tests/mlx90614_test.py
- DHT11 und DHT22 als Testskript eingebaut. Noch nicht in der Bibliothek implementiert

### Neues Skript: AllSkyKamera/sensor_config.sh
- Steuerung der implementierten Sensoren ueber ein kleines Menue
- Sensoren lassen sich damit ausschalten oder anschalten
- config.py wird damit angepasst
- cronjobs werden in der config.py damit definiert und geaendert

Aufruf:
<code>
cd ~/AllSkyKamera
./sensor_config.sh
</code>

### Neues Skript: AllSkyKamera/startstop.sh
Falls die Kamera mal auf der Webseite offline gehen muss, weil z.B. gebastelt wird, kann man die uebertragung auf den Server mit diesem Skript stoppen und starten
Aufruf:
Stoppen der uebertragung:
<code>
cd ~/AllSkyKamera
./startstop.sh stop
</code>
Starten der uebertragung:
<code>
cd ~/AllSkyKamera
./startstop.sh start
</code>

## Bug fixing 
- Sonderzeichne aus allen Skripten entfernt. Nun sollte die Installation wesenlich stabiler laufen

# v2025.10.01_01:

## Neue Funktionen
- Start-Stop-Skript fuer die Bibliothek integriert. Damit kann man die uebertragung an den Server stoppen und wieder starten

# v2025.09.30_02:

Fuer diese neue Version ist eine Neuinstallation erforderlich.
Benutzt dazu bitte das uninstall.sh Skript im AllSkyKamera-Verzeichnis
Daten muessen neu eingegeben werde. Hier auch der Secret-Key.

## Neue Funktionen
- KP-Index fuer Overlay eingebaut
- Installation angepasst und stabilisiert
- Testskript fuer Relaissteuerung eingebaut

## Bug fixing 
- Installation angepasst
- Error in Overlay-Variablen behoben
- kleinere Bugfixes


# v2025.09.30_01:

Neuinstallation ist nich erforderlich.
Es reicht folgender Code fuer das Update:
<code>
cd ~/AllSkyKamera
git pull
</code>
Sobald eine neue Version erscheint, ist das hinfaellig.

## Neue Funktionen
- Integration einer Versionsnummer - wird auch auf der Webseite angezeigt
