import os
from decimal import Decimal
from flask import Flask
from database.app import database as db
from flaskr.security import csrf_token


def create_app(test_config=None):
    # Initialize Flask with an instance folder for local/deployment config files.
    app = Flask(__name__, instance_relative_config=True)
    # For local development only. Set FLASK_SECRET_KEY before real deployment.
    app.config.from_mapping(SECRET_KEY=os.getenv('FLASK_SECRET_KEY', 'dev'))

    # Load optional instance config.py in normal runs, or apply test overrides if provided.
    if test_config is None:
        app.config.from_pyfile('config.py', silent=True)
    else:
        app.config.from_mapping(test_config)

    # Custom Jinja filter to format numbers/decimals as US currency ($1,234.56).
    @app.template_filter('cash')
    def cash(value):
        return '${:,.2f}'.format(Decimal(str(value or 0)))

    # Inject shared template variables (CSRF helper and current month label) across views.
    @app.context_processor
    def common_context():
        from datetime import date
        return dict(csrf_token=csrf_token, current_month=date.today().strftime('%B %Y'))

    # Clean up the request-scoped database connection when the app context tears down.
    @app.teardown_appcontext
    def close_connection(error=None):
        db.close_db(error)

    # Simple health/smoke-check route.
    @app.route('/hello')
    def hello():
        return 'Hello, World!'

    # Import blueprints locally to avoid circular imports during app creation.
    from . import auth, dashboard, financial, workbench

    # Read invite/registration code from environment variables for new user sign-ups.
    app.config['REGISTRATION_CODE'] = os.environ.get('REGISTRATION_CODE')

    # Register all application route blueprints.
    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(workbench.bp)
    app.register_blueprint(financial.bp)
    return app