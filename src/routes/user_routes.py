# src/routes/user_routes.py

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from src.routes.user import active_user_required
from src.models.user import User
from src.models.db import db
from src.services.image_service import upload_profile_image

# Cria um novo Blueprint específico para rotas de usuário
user_api_bp = Blueprint('user_api', __name__)

ALLOWED_IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'webp'}
MAX_AVATAR_BYTES = 5 * 1024 * 1024  # 5 MB

@user_api_bp.route('/profile-picture', methods=['POST'])
@jwt_required()
@active_user_required
def upload_profile_picture():
    current_user_id = get_jwt_identity()
    user = User.query.get(current_user_id)
    if not user:
        return jsonify({'error': 'Usuário não encontrado.'}), 404

    if 'profile_picture' not in request.files:
        return jsonify({'error': 'Nenhum arquivo de imagem enviado.'}), 400

    file = request.files['profile_picture']
    if not file.filename:
        return jsonify({'error': 'Nenhum arquivo selecionado.'}), 400

    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return jsonify({'error': 'Formato inválido. Envie JPG, PNG ou WEBP.'}), 400

    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > MAX_AVATAR_BYTES:
        return jsonify({'error': 'Imagem muito grande. Máximo permitido: 5 MB.'}), 413

    image_url = upload_profile_image(file, current_user_id)
    if not image_url:
        return jsonify({'error': 'Falha no upload da imagem para o servidor externo.'}), 500

    user.profile_image_url = image_url
    db.session.commit()

    return jsonify({
        'message': 'Foto de perfil atualizada com sucesso!', 
        'profile_image_url': image_url
    }), 200