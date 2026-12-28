# Seyon AI — free database edition

## Google Search indexing

Add the Render HTTPS URL as a URL-prefix property in Google Search Console.
Choose HTML tag verification. Copy the value of the tag's content attribute
into the Render environment variable GOOGLE_SITE_VERIFICATION. Save and redeploy,
then click Verify in Search Console. Submit sitemap.xml and request indexing
for the home URL. Google decides whether and when to index the page.

Creative Studio includes PowerPoint generation, vector posters and a local music player.
Vector posters use the text model to choose a simple design. They are SVG illustrations.
Optional generative AI images require a billed Gemini image model. Set
ENABLE_PAID_IMAGES=1 only if you choose to enable paid image generation.
GEMINI_IMAGE_MODEL can select a compatible image model. Audio files are played locally
from the user's device and are not downloaded from a music service.

Deploy as a Docker web service with a persistent Neon PostgreSQL database. No Render disk is required.

## Environment variables

- GEMINI_API_KEY: Gemini API key owned by the server operator
- WORKSPACE_SECRET: a long random value, kept stable across deploys
- DATABASE_URL: the Neon PostgreSQL connection string, including SSL settings
- PUBLIC_ORIGIN: the exact Render HTTPS origin, without a trailing slash

The application creates its tables on first startup. Users can register and retain chat history across restarts. The database must remain within the provider's free limits. Uploaded attachments are stored in the database for follow-up questions and consume storage.

## Deployment

Upload core.py, server.py, Dockerfile, requirements.txt and README.md to the root of a GitHub repository. Create a Render Docker web service on the Free plan. Set the environment variables and deploy. Update PUBLIC_ORIGIN to the actual Render URL after it is assigned.

Use the same HTTPS URL in the Windows and Android apps. Do not upload API keys or database connection strings to GitHub.

Free hosting can sleep and have a startup delay. Provider quotas and Gemini API costs may apply. Existing SQLite data is not automatically transferred. This project is a small group prototype and needs usage limits and operational review before public release.
