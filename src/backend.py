import os

from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

from hybrid_defense import TAEDSystem

MAX_EMAIL_CHARS = 20000

app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), '..', 'templates'))
app.config['MAX_CONTENT_LENGTH'] = 256 * 1024  # reject oversized requests
CORS(app)

print(" [Server] Loading TAED Engine...")
system = TAEDSystem()


@app.route('/')
def home():
    return render_template('index.html')


@app.route('/health')
def health():
    return jsonify({'status': 'ok', 'model': system.model_name})


@app.route('/analyze', methods=['POST'])
def analyze():
    data = request.get_json(silent=True) or {}
    email_text = data.get('text', '') or data.get('email', '')
    if not isinstance(email_text, str) or not email_text.strip():
        return jsonify({'error': 'No text provided'}), 400
    if len(email_text) > MAX_EMAIL_CHARS:
        return jsonify({'error': f'Email is too long (limit {MAX_EMAIL_CHARS} characters)'}), 413
    try:
        result = system.analyze_email(email_text, user_feedback=data.get('feedback'))
    except Exception:
        # Log the traceback on the server; never send internals or email text back to the browser.
        app.logger.exception('analyze failed')
        return jsonify({'error': 'Analysis failed'}), 500
    # Log the outcome only, not the email contents: visitors may paste real emails.
    app.logger.info('prediction=%s trust=%.2f', result['prediction'], result['trust_score'])
    return jsonify(result)


if __name__ == '__main__':
    # Debug mode exposes an interactive debugger; only enable it on your own machine.
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)),
            debug=os.environ.get('FLASK_DEBUG') == '1')
