# Generador de imágenes y videos para Claude (MCP + API Mart)
Bloom Universo Digital

Archivos: server.py, requirements.txt, Dockerfile

Variables de entorno en Render:
- APIMART_API_KEY      (obligatoria: tu clave de API Mart, empieza con sk-)
- MCP_SECRET           (recomendada: una clave larga inventada por ti)
- APIMART_IMAGE_MODEL  (opcional: por defecto gpt-image-2)
- APIMART_RESOLUTION   (opcional: 1k, 2k o 4k; por defecto 1k)
- APIMART_VIDEO_MODEL  (opcional: por defecto veo3.1-fast)

URL para Claude: https://TU-SERVICIO.onrender.com/mcp/TU_MCP_SECRET

Herramientas que ve Claude:
- generar_imagen(prompt, formato)   formatos: 1:1, 2:3, 3:2, 4:5, 9:16, 16:9
- consultar_imagen(task_id)         por si una imagen tarda más de lo normal
- generar_video(prompt, formato, modelo, duracion, imagen_url, audio)
- consultar_video(task_id)          los videos tardan 1-5 min; da el enlace al terminar

Nunca subas tu clave de API Mart a GitHub.
