# TicketRoute

TicketRoute is a local IT support application built with FastAPI, SQLite and the calibrated Linear SVM from the Kaggle training run. A single sign-in opens the employee or IT support workspace according to the account's role.

## Run on Windows

1. Install 64-bit Python 3.13 with the Windows Python launcher enabled.
2. Extract the entire ZIP to a writable folder.
3. Double-click **Start-Ticket-Desk.cmd**. On first launch, it creates a virtual environment and downloads the pinned packages. After setup, prediction and ticket storage run offline.
4. Open http://127.0.0.1:8000/ if the browser does not open. Keep the terminal open while using TicketRoute. Press **Ctrl+C** to stop it.

To start from PowerShell, run these commands from inside the extracted TicketRoute folder.

    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe launch.py

If port 8000 is in use, start on another port and open the corresponding URL.

    .\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001

## Deploy on Render from Docker Hub

1. Start Docker Desktop with Linux containers and create a `ticketroute` repository in Docker Hub. A public repository allows Render to pull the image by URL. For a private repository, add a registry credential in Render.
2. Open a terminal in the extracted `TicketRoute` folder. Replace `YOUR_USERNAME` with your Docker Hub username and run the following commands.

       docker login
       docker build --platform linux/amd64 -t YOUR_USERNAME/ticketroute:v1 .
       docker push YOUR_USERNAME/ticketroute:v1

3. In the Render Dashboard, select **New → Web Service → Existing Image**. Enter `docker.io/YOUR_USERNAME/ticketroute:v1` and select **Connect**.
4. Choose the **Free** instance type and set **Health Check Path** to `/health` under **Advanced**. Select **Deploy**, then open the service URL when the status is **Live**.

The image starts FastAPI on the port supplied by Render and enables separate demo workspaces for each browser. The bundled sample tickets return when the SQLite database is recreated. New tickets on a free instance can reset when the service restarts, redeploys, or spins down.

## Create an employee account

On the sign-in page, select **Create account** and enter your name, work email and a password of at least eight characters. TicketRoute stores the account in SQLite with a salted password hash and immediately opens the Employee workspace. Use the same credentials to sign in again. An employee sees their own tickets, and public registration always creates employee accounts.

On Render in hosted demo mode, new accounts and tickets belong to the current browser's demo workspace. Access to that workspace expires 12 hours after the last sign-in, and Render may reset its SQLite files when the service restarts.

## Demo accounts

| Workspace | Email | Password |
| --- | --- | --- |
| Employee | employee@ticketdesk.example | ticket-demo |
| IT Support Agent | agent@ticketdesk.example | ticket-demo |

The two demo buttons fill the credentials. The sample records also include employee accounts for Noor Alam and Sara Rahman, used to demonstrate separate ticket access. Keep this installation on loopback as configured. The database is created automatically at **data/ticket_desk.sqlite3**. Tickets and activity persist between restarts.

## Try the ticket workflow

1. Sign in as Employee and select **New ticket**.
2. Enter “Retire a workstation” as the subject and “The device has reached end of life.” as the description. The ticket appears as **Needs review**.
3. Sign out and sign in as IT Support Agent. Open **Review queue**, select the ticket and assign it to **EOL**.
4. Mark it **Resolved**, write a resolution for the requester and save.
5. Sign in as Employee again to read the note and activity. If you keep a workspace open in another tab, use **Refresh** to see the latest changes.

The agent can also search and filter tickets, change the queue, reopen resolved tickets and view queue and routing analytics. The historical activity remains visible after reopening.

## SQL routing analytics

Open **Analytics** from the IT Support Agent workspace. FastAPI serves the report at `GET /api/analytics` using SQLite `COUNT`, `CASE`, `AVG` and `GROUP BY`. The report shows each ticket's initial routing outcome, current queue and review status, reasons for manual review, and mean prediction confidence for both initial routing paths.

The override count measures tickets whose assigned queue has differed from the model's suggestion after an agent update. Mean resolution time measures elapsed time from submission to resolution for currently resolved tickets. Confidence is the model's reported probability for its suggested queue. Measuring accuracy requires verified category labels.

## Routing and project files

New tickets go through the original Kaggle TF-IDF and model pipeline via **helpdesk_predict.py**. Its routing configuration uses a confidence threshold of 0.425. A low-confidence result or explicit EOL request goes to manual review. The employee sees the assigned queue and activity. An agent also sees the predicted queue, score and review reason.

- **app.py** contains the API, role checks and SQLite logic.
- **web/** contains the login and dashboard interface.
- **models/** contains the Kaggle model and routing configuration.
- **requirements.txt** pins the Kaggle inference packages and local web server.
- **tests/test_app.py** verifies the API and model with an isolated test database.

To run the integration tests after setup, use the following commands.

    .\.venv\Scripts\python.exe -m pip install httpx==0.28.1
    .\.venv\Scripts\python.exe -m unittest discover -s tests -v

The model was trained using the [Hugging Face distribution](https://huggingface.co/datasets/tasksource/it-support-tickets) of Leonardo Santiago Benitez Pereira’s *Classification of IT Support Tickets*, [Zenodo version 2](https://doi.org/10.5281/zenodo.7648117), CC BY 4.0.
