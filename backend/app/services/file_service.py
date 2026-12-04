import os
import uuid
from werkzeug.utils import secure_filename
from flask import current_app

class FileService:
    ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}

    @staticmethod
    def is_allowed_file(filename):
        return os.path.splitext(filename)[1].lower() in FileService.ALLOWED_EXTENSIONS

    @staticmethod
    def save_file(file_storage, folder):
        """
        Save a file to the specified folder within static/uploads.
        
        Args:
            file_storage: The FileStorage object from flask request.
            folder: The subfolder in static/uploads (e.g. 'tickets', 'notes').
            
        Returns:
            The relative URL to the saved file or None if failed.
        """
        if not file_storage:
            return None
            
        filename = secure_filename(file_storage.filename)
        if not filename:
            return None
            
        ext = os.path.splitext(filename)[1].lower()
        if not FileService.is_allowed_file(filename):
            return None
            
        new_filename = f"{uuid.uuid4()}{ext}"
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', folder)
        
        if not os.path.exists(upload_dir):
            os.makedirs(upload_dir, exist_ok=True)
            
        image_path = os.path.join(upload_dir, new_filename)
        file_storage.save(image_path)
        
        return f"/static/uploads/{folder}/{new_filename}"

    @staticmethod
    def delete_file(file_url):
        """Delete a stored upload file referenced by its relative URL.

        Ignores empty values, external URLs, path-traversal attempts outside
        `static/uploads`, and already-missing files so callers can clean up
        safely after DB commits.
        """
        if not file_url or not isinstance(file_url, str):
            return False

        from urllib.parse import urlsplit

        normalized = file_url.strip().replace('\\', '/')
        parsed = urlsplit(normalized)
        if parsed.scheme or parsed.netloc:
            return False

        clean_path = parsed.path
        if clean_path.startswith('/static/uploads/'):
            rel_path = clean_path[len('/static/uploads/'):].lstrip('/')
        elif clean_path.startswith('static/uploads/'):
            rel_path = clean_path[len('static/uploads/'):].lstrip('/')
        else:
            return False

        if not rel_path:
            return False

        uploads_root = os.path.realpath(os.path.join(current_app.root_path, 'static', 'uploads'))
        target_path = os.path.realpath(os.path.join(uploads_root, rel_path))
        try:
            in_uploads = os.path.commonpath([uploads_root, target_path]) == uploads_root
        except ValueError:
            return False

        if not in_uploads or target_path == uploads_root:
            return False

        if not os.path.isfile(target_path):
            return False

        try:
            os.remove(target_path)
            return True
        except OSError:
            return False
