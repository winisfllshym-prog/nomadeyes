## Render deployment

This project is ready to deploy on Render.

### Files already prepared

- `app.py`
- `templates/index.html`
- `static/style.css`
- `static/app.js`
- `requirements.txt`
- `render.yaml`
- `runtime.txt`
- `.gitignore`

### What you need to do

1. Push this project to a GitHub repository.
2. Create a new Web Service in Render from that repository.
3. Render will detect `render.yaml` automatically.
4. In Render, add the environment variable:
   - `OPENROUTER_API_KEY` = your real key
5. Deploy.

### After deployment

- The site will be public over HTTPS.
- Browser microphone access will work on supported browsers.
- If speech recognition is unavailable, users can still type commands into the text box.

### Local run

```powershell
uvicorn app:app --reload
```

### Health check

```text
/healthz
```
