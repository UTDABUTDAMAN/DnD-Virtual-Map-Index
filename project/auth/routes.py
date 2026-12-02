from urllib.parse import urlparse, urljoin
from flask import render_template, request, redirect, url_for, session, flash
from sqlalchemy import select, func, or_
from project import db
from project.main.models import User
from . import auth_bp
from .utils import is_authenticated


def is_safe_url(target):
    """Ensure redirect URL points to the same host."""
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'GET' and is_authenticated():
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        next_page = request.form.get('next') or request.args.get('next')

        if not username or len(username) < 3 or len(username) > 80:
            flash('Username must be between 3 and 80 characters.', 'error')
            return render_template('auth/register.html', username=username, email=email)

        if not email or '@' not in email or len(email) > 255:
            flash('Please provide a valid email address.', 'error')
            return render_template('auth/register.html', username=username, email=email)

        if not password or len(password) < 6:
            flash('Password must be at least 6 characters long.', 'error')
            return render_template('auth/register.html', username=username, email=email)

        if password != confirm_password:
            flash('Passwords do not match.', 'error')
            return render_template('auth/register.html', username=username, email=email)

        existing = db.session.execute(
            select(User).where(
                or_(
                    func.lower(User.username) == username.lower(),
                    func.lower(User.email) == email.lower(),
                )
            )
        ).scalar_one_or_none()

        if existing:
            if existing.username.lower() == username.lower():
                flash('That username is already taken.', 'error')
            else:
                flash('An account with that email already exists.', 'error')
            return render_template('auth/register.html', username=username, email=email)

        user = User(username=username, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        session.clear()
        session['user_id'] = user.id
        flash(f'Account created! Welcome, {user.username}.', 'success')

        if next_page and is_safe_url(next_page):
            return redirect(next_page)
        return redirect(url_for('main.dashboard'))

    return render_template('auth/register.html')


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET' and is_authenticated():
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        identifier = request.form.get('identifier', '').strip()
        password = request.form.get('password', '')
        next_page = request.form.get('next') or request.args.get('next')

        if not identifier or not password:
            flash('Please enter your username/email and password.', 'error')
            return render_template('auth/login.html', identifier=identifier)

        user = db.session.execute(
            select(User).where(
                or_(
                    func.lower(User.username) == identifier.lower(),
                    func.lower(User.email) == identifier.lower(),
                )
            )
        ).scalar_one_or_none()

        if user and user.check_password(password):
            session.clear()
            session['user_id'] = user.id
            flash(f'Welcome back, {user.username}!', 'success')

            if next_page and is_safe_url(next_page):
                return redirect(next_page)
            return redirect(url_for('main.dashboard'))

        flash('Invalid username/email or password.', 'error')
        return render_template('auth/login.html', identifier=identifier)

    return render_template('auth/login.html')


@auth_bp.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))
