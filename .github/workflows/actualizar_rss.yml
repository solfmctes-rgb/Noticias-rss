name: Actualizar Feed RSS Noticias

on:
  schedule:
    - cron: "0 */3 * * *"
  workflow_dispatch:

permissions:
  contents: write

jobs:
  actualizar-rss:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          if [ -f requirements.txt ]; then
            pip install -r requirements.txt
          fi
          pip install feedparser requests beautifulsoup4

      - name: Run RSS scripts
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          PIXABAY_API_KEY: ${{ secrets.PIXABAY_API_KEY }}
          UNSPLASH_ACCESS_KEY: ${{ secrets.UNSPLASH_ACCESS_KEY }}
        run: |
          python rss_automatico_gratis.py
          python rss_ole_deportes.py
          python rss_gobierno.py
          python rss_municipalidad.py
          python rss_actualidad_tec.py
          python rss_policiales.py
          python rss_politica.py

      - name: Publish XMLs to GitHub Pages
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add -A
          if ! git diff --staged --quiet; then
            git commit -m "Actualizar feeds RSS automáticamente"
            git push
          else
            echo "Sin cambios en los archivos RSS."
          fi
