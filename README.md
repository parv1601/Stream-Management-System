# Streaming Data Management System (SDMS)

## 1. Overview of the Project
The SDMS is a simulation platform for real-time streaming data, particularly focused on intelligent traffic control. It is composed of a continuous stream of events (like sensors, general events, and commands) that run concurrently. The project accepts configuration inputs (like window sizes, streams) and uses various streaming windows (Sliding, Tumbling, Landmark) to process query requests continuously in the background and insert them into an output buffer for real-time visualization. It features a complete Flask backend with a dashboard frontend, powered by MySQL underneath.

## 2. Setup and Run Guide

### A. Environment Setup
Create a virtual environment and install the required Python packages. Let's start the project!

1. **Clone the repository and enter the directory**:
   ```bash
   cd dm-project
   ```

2. **Create and Activate a Virtual Environment**:
   ```bash
   python3 -m venv myenv
   source myenv/bin/activate
   ```

3. **Install Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

### B. Database Setup & Configurations
The project uses MySQL as its central operational datastore for stream querying.

1. Create a MySQL database named `trafficdb` and a user that has access to it.
2. Update your MySQL database connection credentials variables in `config.json` inside the root folder:
    ```json
    {
        "database": {
            "user": "root",
            "unix_socket": "/var/run/mysqld/mysqld.sock",
            "database": "trafficdb",
            "password": "your_password"
        }
    }
    ```
3. Initialize the schema and streams:
   Log into MySQL and execute the source files located in the `database` folder.
   ```bash
   mysql -u root -p trafficdb < database/setup_sdms.sql
   mysql -u root -p trafficdb < database/static.sql
   mysql -u root -p trafficdb < database/temp.sql
   mysql -u root -p trafficdb < database/reset_streams.sql
   ```

### C. Running the Application
Start the simulation backend, which also hosts the visualizer frontend.
```bash
python3 app.py
```
After successful launch, visit `http://127.0.0.1:5000` to start interacting securely!

## 3. Project File Roles

- **`app.py`**: The main Flask application entry point. Serves the web frontend, controls the system state via API routing (starting/stopping simulations, window configurations), and orchestrates the input/monitor/processor background processes.
- **`input_generator.py`**: A continuously running script that acts as a mock hardware module. It randomly dumps dynamically generated XML streams of simulated sensor, event, and command data into the `data` folder based on logical ticks.
- **`input_monitor.py`**: Listens for the simulated XML file outputs coming from `input_generator.py`. Once detected, validates them against XSD schemas, splits them according to the traffic configuration, and injects parsed components into the system database. 
- **`query_processor.py`**: Evaluates stream windows and fires SQL-based queries mapped from user constraints. Pushes derived real-time analytics to the output buffer where the frontend can query statuses.
- **`configs/traffic.xml`**: Preconfigured window sizes and settings defining boundaries applied toward streams.
- **`data/`**: The local directory buffer used dynamically to hold random generated XML bursts before processing ingestion.
- **`database/`**: Contains the complete schema scripts responsible for formatting and resetting tables containing historical, live stream, and output buffer statistics.
- **`frontend/`**: The static HTML, JS, CSS dashboard. Handles dashboard interactions, dragging actions, API calling, and rendering charts & live monitors.
- **`input_schemas/`**: Provides XSD (XML Schema Definition) files mapped strictly to valid event formats, ensuring monitor processes do not inject invalid records downstream.