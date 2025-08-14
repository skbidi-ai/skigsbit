from flask import Flask, jsonify
import logging
import datetime
import os

logger = logging.getLogger(__name__)

def create_app():
    """Create and configure Flask application"""
    app = Flask(__name__)
    
    # Store bot start time
    start_time = datetime.datetime.utcnow()
    
    @app.route('/')
    def health_check():
        """Basic health check endpoint"""
        return jsonify({
            'status': 'healthy',
            'service': 'Discord WFL Bot',
            'timestamp': datetime.datetime.utcnow().isoformat(),
            'uptime_seconds': (datetime.datetime.utcnow() - start_time).total_seconds()
        })
    
    @app.route('/uptime')
    def uptime():
        """Uptime monitoring endpoint"""
        uptime_delta = datetime.datetime.utcnow() - start_time
        uptime_seconds = uptime_delta.total_seconds()
        
        return jsonify({
            'status': 'online',
            'uptime_seconds': uptime_seconds,
            'uptime_human': str(uptime_delta),
            'start_time': start_time.isoformat(),
            'current_time': datetime.datetime.utcnow().isoformat()
        })
    
    @app.route('/status')
    def status():
        """Detailed status endpoint"""
        return jsonify({
            'bot_name': 'Discord WFL Bot',
            'version': '1.0.0',
            'status': 'running',
            'monitoring_channel': '1401169397850308708',
            'reaction_emojis': [':W1:', ':F1:', ':L1:'],
            'uptime_seconds': (datetime.datetime.utcnow() - start_time).total_seconds(),
            'environment': {
                'python_version': os.sys.version.split()[0],
                'discord_token_configured': bool(os.getenv('DISCORD_TOKEN'))
            }
        })
    
    @app.route('/ping')
    def ping():
        """Simple ping endpoint for monitoring"""
        return jsonify({
            'status': 'pong',
            'timestamp': datetime.datetime.utcnow().isoformat(),
            'bot_active': True
        })
    
    @app.errorhandler(404)
    def not_found(error):
        """Handle 404 errors"""
        return jsonify({'error': 'Endpoint not found'}), 404
    
    @app.errorhandler(500)
    def internal_error(error):
        """Handle 500 errors"""
        logger.error(f'Internal server error: {error}')
        return jsonify({'error': 'Internal server error'}), 500
    
    # Add request logging
    @app.before_request
    def log_request():
        from flask import request
        logger.info(f'Incoming request: {request.method} {request.path} from {request.remote_addr}')
    
    return app
