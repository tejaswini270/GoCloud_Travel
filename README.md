# GoCloud Travel Project

## Folder structure

```text
GoCloud_Travel_Project/
├── app.py
├── problem_statement.md
├── requirements.txt
├── README.md
├── templates/
│   └── index.html
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       └── main.js
└── instance/
    └── gocloud.db   (created automatically when the app runs)
```

## Run locally

1. Install Python 3.10 or newer.
2. Open a terminal in this project folder.
3. Create and activate a virtual environment (recommended).
4. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

5. Start the application:

   ```bash
   python app.py
   ```

6. Open `http://127.0.0.1:5000` in your browser.

The database and its tables are created automatically on first request.

## Backend routes

| Method | Route | Purpose |
|---|---|---|
| GET | `/` | Website home page |
| POST | `/auth/signup` | Create account |
| POST | `/auth/login` | Log in |
| POST | `/auth/logout` | Log out |
| GET | `/auth/me` | Current session user |
| POST | `/bookings` | Submit a trip enquiry |
| GET | `/bookings` | List bookings for logged-in user |
| GET | `/health` | API health check |

## Notes
- This is a student/demo project, not a live booking or payment platform.
- Passwords are hashed on the server; do not use real personal passwords in a demo.
- Set a strong `SECRET_KEY` environment variable before deployment.
- Package availability and prices are sample values only.
