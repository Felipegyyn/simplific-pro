from flask import Blueprint, jsonify, request, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from src.routes.user import active_user_required
from datetime import datetime, timedelta
import calendar # <--- ADICIONE ESTA LINHA AQUI
import hashlib
import hmac
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from src.models.db import db
from src.models.extended import ScheduleEvent
from src.models.user import User
from flask import redirect, url_for
from src.services.google_calendar_service import get_google_auth_flow, add_event_to_google, delete_event_from_google
import os

schedule_bp = Blueprint('schedule', __name__)


def _generate_ics_token(user_id):
    secret = current_app.config['SECRET_KEY'].encode('utf-8')
    msg = f"ics-feed:{int(user_id)}".encode('utf-8')
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def _sign_google_oauth_state(user_id):
    serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
    return serializer.dumps({'uid': int(user_id)}, salt='google-oauth-state')


def _verify_google_oauth_state(state_token, max_age=600):
    serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
    data = serializer.loads(state_token, salt='google-oauth-state', max_age=max_age)
    return int(data['uid'])

@schedule_bp.route('/schedule', methods=['GET'])
@jwt_required()
@active_user_required # <-- TRAVA APLICADA
def get_schedule_events():
    user_id = get_jwt_identity()
    events = ScheduleEvent.query.filter_by(user_id=user_id).all()
    return jsonify([event.to_dict() for event in events])

# ▼▼▼ SUBSTITUA A FUNÇÃO create_schedule_event POR ESTA ▼▼▼

# ▼▼▼ SUBSTITUA A FUNÇÃO create_schedule_event POR ESTA ▼▼▼

@schedule_bp.route('/schedule', methods=['POST'])
@jwt_required()
@active_user_required
def create_schedule_event():
    user_id = get_jwt_identity()
    data = request.json

    # 1. Captura dados básicos
    title = data.get('title')
    description = data.get('description')
    date_str = data.get('event_date')
    time_str = data.get('event_time')
    event_type = data.get('type')
    priority = data.get('priority')
    amount = data.get('amount')
    category = data.get('category')
    
    # 2. Captura novos dados (Meet, Email e RECORRÊNCIA)
    create_meet = data.get('create_meet', False)
    attendee_email = data.get('attendee_email')
    is_recurring = data.get('is_recurring', False)
    recurrence_count = data.get('recurrence_count', 1)

    # 3. Validação
    if not title or not date_str or not event_type:
        return jsonify({'error': 'Título, data e tipo são obrigatórios'}), 400

    try:
        base_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'error': 'Data inválida'}), 400

    # Ajusta e garante que a contagem é um número inteiro válido (limite máximo de 60 meses)
    if not is_recurring or not isinstance(recurrence_count, int) or recurrence_count < 1:
        recurrence_count = 1
    elif recurrence_count > 60:
        return jsonify({'error': 'A recorrência máxima permitida é de 60 meses.'}), 400

    user = User.query.get(user_id)
    created_events = []

    # --- Função Mágica para somar meses considerando os finais de mês (28/30/31) ---
    def add_months(sourcedate, months):
        month = sourcedate.month - 1 + months
        year = int(sourcedate.year + month / 12)
        month = month % 12 + 1
        day = min(sourcedate.day, calendar.monthrange(year, month)[1])
        return datetime(year, month, day).date()

    # 4. O Loop de Criação (Roda 1 vez se for evento único, ou X vezes se for recorrente)
    for i in range(recurrence_count):
        # Soma os meses na data base (o primeiro loop soma 0)
        current_date = add_months(base_date, i)
        
        # Adiciona o sufixo visual se for recorrente, ex: "Seguro Carro (1/12)"
        current_title = f"{title} ({i+1}/{recurrence_count})" if is_recurring else title

        event = ScheduleEvent(
            user_id=user_id,
            title=current_title,
            description=description,
            date=current_date,
            time=time_str,
            type=event_type,
            priority=priority,
            value=float(amount) if amount else None,
            category=category
        )

        db.session.add(event)
        db.session.commit() # Salva um a um para garantir o ID e a ordem correta
        created_events.append(event)

        # --- INTEGRAÇÃO GOOGLE ---
        try:
            if user and user.google_calendar_token:
                print(f"Sincronizando evento '{current_title}' com Google Calendar...")
                
                google_result = add_event_to_google(
                    user, 
                    event, 
                    attendee_email=attendee_email, 
                    create_meet=create_meet
                )
                
                if google_result:
                    if isinstance(google_result, dict):
                        event.google_event_id = google_result.get('id')
                        
                        meet_link = google_result.get('meet_link')
                        if meet_link:
                            desc_atual = event.description or ""
                            event.description = f"{desc_atual}\n\nLink da Reunião: {meet_link}".strip()
                    else:
                        event.google_event_id = google_result
                    
                    db.session.commit()
                    
        except Exception as e:
            print(f"Erro na integração Google para o evento '{current_title}': {e}")
            # Ignora o erro para que o loop não pare e continue criando os próximos meses

    # Retorna o primeiro evento gerado para manter a compatibilidade do Frontend
    return jsonify({'success': True, 'event': created_events[0].to_dict()}), 201

# ▼▼▼ SUBSTITUA A FUNÇÃO update_schedule_event PELA VERSÃO ABAIXO ▼▼▼
@schedule_bp.route('/schedule/<int:event_id>', methods=['PUT'])
@jwt_required()
@active_user_required # <-- TRAVA APLICADA
def update_schedule_event(event_id):
    user_id = get_jwt_identity()
    event = ScheduleEvent.query.filter_by(id=event_id, user_id=user_id).first()

    if not event:
        return jsonify({'error': 'Evento não encontrado'}), 404

    data = request.json
    
    # Lógica de atualização flexível
    if 'title' in data:
        event.title = data['title']
    if 'description' in data:
        event.description = data['description']
    if 'event_date' in data:
        try:
            event.date = datetime.strptime(data['event_date'], '%Y-%m-%d').date()
        except (ValueError, TypeError):
            return jsonify({'error': 'Formato de data inválido'}), 400
    if 'event_time' in data:
        event.time = data['event_time']
    if 'type' in data:
        event.type = data['type']
    if 'priority' in data:
        event.priority = data['priority']
    if 'amount' in data:
        event.value = float(data['amount']) if data['amount'] is not None else None
    if 'category' in data:
        event.category = data['category']
    if 'status' in data and data['status'] == 'concluido':
        event.is_completed = True
    
    db.session.commit()
    return jsonify(event.to_dict()), 200

@schedule_bp.route('/schedule/<int:event_id>', methods=['DELETE'])
@jwt_required()
@active_user_required # <-- TRAVA APLICADA
def delete_schedule_event(event_id):
    user_id = get_jwt_identity()
    event = ScheduleEvent.query.filter_by(id=event_id, user_id=user_id).first()

    if not event:
        return jsonify({'error': 'Evento não encontrado'}), 404

    if event.google_event_id:
        user = User.query.get(user_id)
        delete_event_from_google(user, event.google_event_id)

    db.session.delete(event)
    db.session.commit()

    return '', 204


# --- ROTAS DE AUTENTICAÇÃO GOOGLE ---

@schedule_bp.route('/schedule/google/auth', methods=['GET'])
@jwt_required()
@active_user_required
def google_auth():
    """Inicia o fluxo de login com o Google com state assinado (anti-CSRF)."""
    user_id = get_jwt_identity()

    # Cria o fluxo
    flow = get_google_auth_flow()

    signed_state = _sign_google_oauth_state(user_id)
    authorization_url, _ = flow.authorization_url(
        access_type='offline',      # Pede acesso para quando user estiver offline
        prompt='consent',           # <--- OBRIGATÓRIO: Força o Google a gerar o Refresh Token
        include_granted_scopes='true',
        state=signed_state
    )

    return jsonify({'auth_url': authorization_url})

@schedule_bp.route('/schedule/google/callback', methods=['GET'])
def google_callback():
    """Recebe o usuário de volta do Google com o código e valida o state assinado."""
    code = request.args.get('code')
    state = request.args.get('state')

    if not code or not state:
        return "Erro: Código ou estado ausente.", 400

    try:
        verified_user_id = _verify_google_oauth_state(state)
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return "Erro: Estado OAuth inválido ou expirado. Inicie a conexão novamente.", 400

    try:
        # Troca o código por tokens
        flow = get_google_auth_flow()
        flow.fetch_token(code=code)
        credentials = flow.credentials

        # Salva no banco
        user = User.query.get(verified_user_id)
        if user:
            user.google_calendar_token = credentials.token
            user.google_calendar_refresh_token = credentials.refresh_token
            db.session.commit()

            # Redireciona de volta para o Frontend
            frontend_url = os.getenv("FRONTEND_URL", "https://simplificpro.com")
            return redirect(f"{frontend_url}/#/schedule?google_connected=success")

        return "Usuário não encontrado.", 404

    except Exception as e:
        print(f"Erro no callback do Google: {e}")
        return "Erro na integração com Google Calendar.", 500


@schedule_bp.route('/schedule/feed-url', methods=['GET'])
@jwt_required()
@active_user_required
def get_calendar_feed_url():
    """Retorna a URL assinada do feed ICS apenas para o usuário autenticado."""
    user_id = int(get_jwt_identity())
    token = _generate_ics_token(user_id)
    base_url = os.getenv('BASE_URL', '').rstrip('/')
    path = f"/api/schedule/feed/{user_id}/calendar.ics?token={token}"
    full_url = f"{base_url}{path}" if base_url else path
    return jsonify({'feed_url': full_url, 'token': token}), 200


@schedule_bp.route('/schedule/feed/<int:user_id>/calendar.ics')
def calendar_feed(user_id):
    """Gera um arquivo ICS compatível com Apple/Outlook exigindo token HMAC assinado."""
    provided_token = str(request.args.get('token') or '')
    expected_token = _generate_ics_token(user_id)
    if not provided_token or not hmac.compare_digest(provided_token, expected_token):
        return jsonify({'error': 'Token de acesso ao calendário ausente ou inválido.'}), 401

    events = ScheduleEvent.query.filter_by(user_id=user_id).all()
    
    # Cabeçalho do arquivo ICS
    ics_content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Simplific Pro//Finance Schedule//PT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Simplific Financeiro",
        "X-WR-TIMEZONE:America/Sao_Paulo",
    ]
    
    for event in events:
        if not event.date:
            continue
        try:
            parsed_time = datetime.strptime(event.time, "%H:%M").time() if event.time else datetime.min.time()
        except ValueError:
            parsed_time = datetime.min.time()
        start_dt = datetime.combine(event.date, parsed_time)
        end_dt = start_dt + timedelta(hours=1)
        
        ics_content.append("BEGIN:VEVENT")
        ics_content.append(f"UID:simplific-{event.id}@simplificpro.com")
        ics_content.append(f"DTSTAMP:{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}")
        ics_content.append(f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}")
        ics_content.append(f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}")
        ics_content.append(f"SUMMARY:[Simplific] {event.title}")
        ics_content.append(f"DESCRIPTION:{event.description or ''}")
        ics_content.append("END:VEVENT")
        
    ics_content.append("END:VCALENDAR")
    
    return "\n".join(ics_content), 200, {
        'Content-Type': 'text/calendar; charset=utf-8',
        'Content-Disposition': 'attachment; filename="simplific.ics"'
    }
