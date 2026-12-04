from django.shortcuts import render , redirect 
from django.template.loader import render_to_string
from django.contrib.auth.decorators import login_required

def index(request):
    
    return render(request, 'core/index.html')


# views.py
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from .models import CustomUser

def login_view(request):
    if request.method == 'POST':
        teamname = request.POST.get('teamname')
        password = request.POST.get('password')

        user = authenticate(request, username=teamname, password=password)

        if user is not None:
            login(request, user)
            return redirect('core:index')  # change this to wherever you want to redirect after login
        else:
            messages.error(request, 'Invalid team name or password.')

    return render(request, 'core/login.html')  # your login form template

def logout_view(request):
    logout(request)
    return redirect('core:login')  # back to login page

from .models import Challenge , Phase
def challenges(request):
    if not request.user.is_authenticated:
        messages.error(request, 'You have to login to access this page')
        return redirect('core:login')

    challenges = Challenge.objects.filter(is_visible=True)
    challenges = challenges.filter(phase__is_active=True)
    
    phase = Phase.objects.filter(is_active=True).first()

    for challenge in challenges:
        challenge.is_submitted = Submission.objects.filter(user=request.user, challenge=challenge).exists()

    return render(request, 'core/challenges.html', {'challenges': challenges , 'phase':phase})

from .models import Hint, Submission
from django.db.models import Sum
@login_required
def challenge_details(request , pk):
    challenge = Challenge.objects.get(pk=pk)  # Assuming you have a Challenge model
    is_submitted = False
    hints = list(challenge.hint_set.all().order_by('hint_number', 'id'))
    unlocked_hint_ids = set(
        UserHint.objects.filter(user=request.user, hint__challenge=challenge).values_list('hint_id', flat=True)
    )
    for h in hints:
        h.is_unlocked = h.id in unlocked_hint_ids
        h.abs_value = abs(h.value)

    if request.method == 'POST':
        diagnosis = request.POST.get('diagnosis')
        user = request.user
        if user.is_authenticated:

            submission = Submission(user=user, challenge=challenge, solution=diagnosis)
            submission.save()
            messages.success(request, 'Your submission has been recorded.')
        else:
            messages.error(request, 'You need to be logged in to submit a solution.')

    if request.user.is_authenticated:
        is_submitted = Submission.objects.filter(user=request.user, challenge=challenge).exists()
    else:
        is_submitted = False


    return render(request, 'core/challenge_details.html', {'challenge': challenge, 'hints': hints , 'is_submitted': is_submitted})


@login_required
def profile(request):
    if request.user.is_authenticated:
        user = request.user
        submissions = Submission.objects.filter(user=user)
        return render(request, 'core/profile.html', {'user': user, 'submissions': submissions})
    else:
        return redirect('core:login')  



# views.py
from django.http import JsonResponse
from .models import Hint, UserHint
from django.shortcuts import get_object_or_404

@login_required
def use_hint(request, hint_id):
    hint = get_object_or_404(Hint, pk=hint_id)
    user = request.user

    # Already used
    already_used = UserHint.objects.filter(user=user, hint=hint).exists()
    if already_used:
        return JsonResponse({
            'hint_html': render_to_string('partials/hint_content.html', {'hint': hint}),
            'charged': False,
            'hint_value': hint.value,
            'new_score': user.score,
        })

    # Not enough points (only applies when hint deducts points, i.e., hint.value > 0)
    if hint.value > 0 and user.score < hint.value:
        return JsonResponse({'error': 'Not enough points'}, status=403)

    # Deduct points (if hint.value > 0) or add points (if hint.value < 0) and save usage
    user.score -= hint.value
    user.save()
    UserHint.objects.create(user=user, hint=hint)

    return JsonResponse({
        'hint_html': render_to_string('partials/hint_content.html', {'hint': hint}),
        'charged': True,
        'hint_value': hint.value,
        'new_score': user.score,
    })

@login_required
def leaderboard(request):
    users = CustomUser.objects.all().order_by('-score')[:10]
    return render(request, 'core/leaderboard.html', {'users': users})

@login_required
def api_leaderboard(request):
    users = CustomUser.objects.all().order_by('-score')
    users = users.exclude(is_staff=True)
    if not users:
        return JsonResponse({'error': 'No users found'}, status=404)
    data = [{'teamname': user.teamname, 'score': user.score} for user in users]
    return JsonResponse(data, safe=False)


from django.db import transaction

# Admin Dashboard Views
from django.contrib.auth.decorators import user_passes_test
from django.db.models import Count, Q, Sum, Max
from collections import defaultdict

def is_admin(user):
    """Check if user is staff"""
    return user.is_staff

@user_passes_test(is_admin)
def admin_dashboard(request):
    """
    Enhanced Admin Dashboard with:
    - Scoped validation: admins can only validate submissions for their own cases
    - Read-only review: admins can inspect other admins' cases and student responses
    - Supreme admin full privileges
    - Integrated Admin Leaderboard
    - Detailed analytics and KPIs
    """
    user = request.user
    is_supreme_admin = (user.username == "admin")
    
    # 1. Fetch all challenges with author & phase pre-loaded
    all_challenges = Challenge.objects.all().select_related('author', 'phase').order_by('id')
    
    # 2. Fetch all submissions with user & challenge details
    all_submissions = Submission.objects.all().select_related(
        'user', 'challenge', 'challenge__author'
    ).order_by('-submission_time')
    
    # 3. Pre-fetch hints grouped by (user_id, challenge_id) to avoid N+1 queries
    all_user_hints = UserHint.objects.select_related('hint').all().order_by('used_at')
    user_hints_map = defaultdict(list)
    for uh in all_user_hints:
        user_hints_map[(uh.user_id, uh.hint.challenge_id)].append({
            'title': uh.hint.title,
            'value': uh.hint.value,
            'number': uh.hint.hint_number,
            'used_at': uh.used_at.strftime('%d %b %Y, %H:%M') if uh.used_at else ''
        })
    
    # 4. Group submissions by challenge
    submissions_by_challenge = defaultdict(list)
    for sub in all_submissions:
        submissions_by_challenge[sub.challenge_id].append(sub)
    
    # 5. Build structured challenges data
    challenges_data = []
    my_challenges_data = []
    other_challenges_data = []
    
    my_cases_count = 0
    my_submissions_count = 0
    pending_validations_all = 0
    pending_validations_my = 0
    correct_validations_all = 0
    false_validations_all = 0
    
    authors_set = set()

    for challenge in all_challenges:
        author_user = challenge.author
        author_name = author_user.username if author_user else "Unassigned"
        if author_name != "Unassigned":
            authors_set.add(author_name)
            
        is_my_case = (author_user == user)
        can_validate = is_supreme_admin or is_my_case
        
        if is_my_case:
            my_cases_count += 1
            
        ch_submissions = submissions_by_challenge.get(challenge.id, [])
        submissions_list = []
        
        ch_pending = 0
        ch_correct = 0
        ch_false = 0
        
        for submission in ch_submissions:
            hints_used = user_hints_map.get((submission.user_id, challenge.id), [])
            total_hint_value = sum(h['value'] for h in hints_used)
            
            is_pending = not submission.is_correct and not submission.is_false
            if is_pending:
                pending_validations_all += 1
                ch_pending += 1
                if is_my_case:
                    pending_validations_my += 1
            elif submission.is_correct:
                correct_validations_all += 1
                ch_correct += 1
            elif submission.is_false:
                false_validations_all += 1
                ch_false += 1
                
            if is_my_case:
                my_submissions_count += 1
                
            submissions_list.append({
                'id': submission.id,
                'team_name': submission.user.teamname,
                'team_id': submission.user.teamid,
                'submission_time': submission.submission_time,
                'solution': submission.solution,
                'is_correct': submission.is_correct,
                'is_false': submission.is_false,
                'status': 'correct' if submission.is_correct else ('false' if submission.is_false else 'pending'),
                'hints_used': hints_used,
                'total_hints_count': len(hints_used),
                'total_hints_value': total_hint_value,
                'can_validate': can_validate,
                'author_name': author_name,
                'challenge_title': challenge.title,
                'challenge_points': challenge.points,
            })
            
        challenge_item = {
            'id': challenge.id,
            'title': challenge.title,
            'description': challenge.description,
            'points': challenge.points,
            'type': challenge.type,
            'difficulty': challenge.difficulty,
            'phase_name': challenge.phase.title if challenge.phase else 'Main',
            'is_visible': challenge.is_visible,
            'author_name': author_name,
            'is_my_case': is_my_case,
            'can_validate': can_validate,
            'submissions': submissions_list,
            'submission_count': len(submissions_list),
            'pending_count': ch_pending,
            'correct_count': ch_correct,
            'false_count': ch_false,
        }
        
        challenges_data.append(challenge_item)
        
        if is_my_case:
            my_challenges_data.append(challenge_item)
        else:
            other_challenges_data.append(challenge_item)
            
    # 6. Admin Leaderboard calculations
    teams = CustomUser.objects.filter(is_staff=False).order_by('-score', 'teamname')
    
    # Aggregate submissions per user
    user_submission_stats = Submission.objects.values('user_id').annotate(
        total_submissions=Count('id'),
        correct_submissions=Count('id', filter=Q(is_correct=True)),
        solved_challenges=Count('challenge_id', distinct=True, filter=Q(is_correct=True)),
        last_submission=Max('submission_time')
    )
    user_stats_map = {s['user_id']: s for s in user_submission_stats}
    
    # Aggregate hints per user
    user_hints_stats = UserHint.objects.values('user_id').annotate(
        hints_count=Count('id'),
        total_penalty=Sum('hint__value')
    )
    user_hints_stat_map = {h['user_id']: h for h in user_hints_stats}
    
    leaderboard_data = []
    for rank, team in enumerate(teams, start=1):
        stat = user_stats_map.get(team.id, {})
        hint_stat = user_hints_stat_map.get(team.id, {})
        leaderboard_data.append({
            'rank': rank,
            'teamname': team.teamname,
            'teamid': team.teamid,
            'score': team.score,
            'solved_count': stat.get('solved_challenges', 0),
            'submissions_count': stat.get('total_submissions', 0),
            'hints_count': hint_stat.get('hints_count', 0),
            'hints_penalty': hint_stat.get('total_penalty', 0) or 0,
            'last_submission': stat.get('last_submission'),
        })

    # Summary Statistics
    stats = {
        'total_cases': len(all_challenges),
        'my_cases': my_cases_count,
        'total_submissions': len(all_submissions),
        'my_submissions': my_submissions_count,
        'pending_all': pending_validations_all,
        'pending_my': pending_validations_my,
        'correct_all': correct_validations_all,
        'false_all': false_validations_all,
        'total_teams': teams.count(),
    }
    
    context = {
        'challenges_data': challenges_data,
        'my_challenges_data': my_challenges_data,
        'other_challenges_data': other_challenges_data,
        'leaderboard_data': leaderboard_data,
        'stats': stats,
        'authors_list': sorted(list(authors_set)),
        'is_supreme_admin': is_supreme_admin,
        'pending_validations_all': pending_validations_all,
    }
    
    return render(request, 'core/admin_dashboard.html', context)


@user_passes_test(is_admin)
def update_submission_status(request, submission_id):
    """
    API endpoint to update submission status (is_correct, is_false).
    Strict authorization: An admin can only validate submissions for cases they authored,
    unless they are a Supreme Admin / Superuser.
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    try:
        submission = Submission.objects.select_related('challenge', 'challenge__author', 'user').get(id=submission_id)
        user = request.user
        is_supreme_admin = (user.username == "admin")
        
        # Check authorization - user must be author of the challenge or supreme admin
        if not is_supreme_admin and submission.challenge.author != user:
            author_display = submission.challenge.author.username if submission.challenge.author else "another admin"
            return JsonResponse({
                'error': f'Permission denied: This case was authored by "{author_display}". You can only validate submissions for your own cases.'
            }, status=403)
        
        # Get the new status values
        is_correct = request.POST.get('is_correct') == 'true'
        is_false = request.POST.get('is_false') == 'true'
        
        # Cannot be both correct and false at once
        if is_correct and is_false:
            return JsonResponse({'error': 'Submission cannot be both correct and false.'}, status=400)
            
        # Update submission
        submission.is_correct = is_correct
        submission.is_false = is_false
        submission.save()
        
        # Sync solved_by relation on challenge
        if is_correct:
            submission.challenge.solved_by.add(submission.user)
        else:
            submission.challenge.solved_by.remove(submission.user)
        
        return JsonResponse({
            'success': True,
            'id': submission.id,
            'is_correct': submission.is_correct,
            'is_false': submission.is_false,
            'status': 'correct' if is_correct else ('false' if is_false else 'pending'),
            'team_name': submission.user.teamname,
            'new_score': submission.user.score
        })
    
    except Submission.DoesNotExist:
        return JsonResponse({'error': 'Submission not found'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)


@user_passes_test(is_admin)
def add_challenge(request):
    """
    Page for admins to create a new clinical case and associated hints.
    """
    user = request.user
    is_supreme_admin = (user.username == "admin")
    
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        points = request.POST.get('points', '').strip()
        case_type = request.POST.get('type', '').strip()
        difficulty = request.POST.get('difficulty', '').strip()
        phase_id = request.POST.get('phase')
        is_visible = request.POST.get('is_visible') in ['on', 'true', '1']
        
        # Validation
        if not title or not description or not points or not case_type or not difficulty:
            messages.error(request, 'Please fill in all required fields (title, specialty, difficulty, points, and clinical presentation).')
            return redirect('core:add_challenge')
            
        try:
            points_val = int(points)
        except ValueError:
            messages.error(request, 'Points must be a valid integer number.')
            return redirect('core:add_challenge')
            
        phase = Phase.objects.filter(id=phase_id).first() if phase_id else None
        
        # Author determination
        if is_supreme_admin and request.POST.get('author_id'):
            author = CustomUser.objects.filter(id=request.POST.get('author_id'), is_staff=True).first() or user
        else:
            author = user
            
        try:
            with transaction.atomic():
                challenge = Challenge.objects.create(
                    title=title,
                    description=description,
                    points=points_val,
                    type=case_type,
                    difficulty=difficulty,
                    phase=phase,
                    is_visible=is_visible,
                    author=author
                )
                
                # Dynamic hints extraction
                hint_indices = request.POST.getlist('hint_idx')
                hints_created = 0
                
                for idx in hint_indices:
                    h_title = request.POST.get(f'hint_title_{idx}', '').strip()
                    h_text = request.POST.get(f'hint_text_{idx}', '').strip()
                    h_value = request.POST.get(f'hint_value_{idx}', '10').strip()
                    h_num = request.POST.get(f'hint_number_{idx}', str(hints_created + 1)).strip()
                    h_image = request.FILES.get(f'hint_image_{idx}')
                    
                    if h_title or h_text:
                        Hint.objects.create(
                            challenge=challenge,
                            title=h_title or f"Hint {hints_created + 1}",
                            hint_text=h_text or "",
                            hint_number=int(h_num) if h_num.isdigit() else (hints_created + 1),
                            value=int(h_value) if h_value.lstrip("-").isdigit() else 10,
                            image=h_image
                        )
                        hints_created += 1
                        
            messages.success(request, f'Clinical case "{challenge.title}" created successfully with {hints_created} hint(s)!')
            return redirect('core:admin_dashboard')
            
        except Exception as e:
            messages.error(request, f'Error creating clinical case: {str(e)}')
            return redirect('core:add_challenge')

    # GET request
    phases = Phase.objects.all().order_by('id')
    staff_users = CustomUser.objects.filter(is_staff=True).order_by('username')
    
    # Recent cases authored by current user (or all for supreme admin)
    if is_supreme_admin:
        recent_cases = Challenge.objects.all().select_related('author', 'phase').order_by('-id')[:6]
    else:
        recent_cases = Challenge.objects.filter(author=user).select_related('phase').order_by('-id')[:6]
        
    specialties = [
        'Neurologie', 'Cardiologie', 'Pneumologie', 'Gastrologie', 'Pédiatrie',
        'Rhumatologie', 'Hématologie', 'ORL', 'Endocrinologie', 'Infectiologie',
        'Médecine interne', 'UMC / Réanimation', 'Néphrologie', 'Dermatologie', 'Psychiatrie'
    ]
    difficulties = ['Easy', 'Medium -', 'Medium', 'Medium +', 'Hard']
    
    context = {
        'phases': phases,
        'staff_users': staff_users,
        'recent_cases': recent_cases,
        'specialties': specialties,
        'difficulties': difficulties,
        'is_supreme_admin': is_supreme_admin,
        'is_editing': False,
        'active_page': 'add_case'
    }
    
    return render(request, 'core/add_challenge.html', context)


@user_passes_test(is_admin)
def edit_challenge(request, pk):
    """
    Page for admins to edit an existing clinical case and its hints.
    """
    challenge = get_object_or_404(Challenge.objects.select_related('author', 'phase'), pk=pk)
    user = request.user
    is_supreme_admin = (user.username == "admin")
    
    # Authorization check
    if not is_supreme_admin and challenge.author != user:
        messages.error(request, 'Permission denied: You can only edit clinical cases you authored.')
        return redirect('core:admin_dashboard')
        
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        points = request.POST.get('points', '').strip()
        case_type = request.POST.get('type', '').strip()
        difficulty = request.POST.get('difficulty', '').strip()
        phase_id = request.POST.get('phase')
        is_visible = request.POST.get('is_visible') in ['on', 'true', '1']
        
        if not title or not description or not points or not case_type or not difficulty:
            messages.error(request, 'Please fill in all required fields.')
            return redirect('core:edit_challenge', pk=pk)
            
        try:
            points_val = int(points)
        except ValueError:
            messages.error(request, 'Points must be a valid integer number.')
            return redirect('core:edit_challenge', pk=pk)
            
        phase = Phase.objects.filter(id=phase_id).first() if phase_id else None
        
        if is_supreme_admin and request.POST.get('author_id'):
            author = CustomUser.objects.filter(id=request.POST.get('author_id'), is_staff=True).first() or challenge.author
            challenge.author = author
            
        try:
            with transaction.atomic():
                challenge.title = title
                challenge.description = description
                challenge.points = points_val
                challenge.type = case_type
                challenge.difficulty = difficulty
                challenge.phase = phase
                challenge.is_visible = is_visible
                challenge.save()
                
                # Hints management
                existing_hint_ids = set(challenge.hint_set.values_list('id', flat=True))
                submitted_hint_ids = set()
                
                hint_indices = request.POST.getlist('hint_idx')
                for idx in hint_indices:
                    h_id = request.POST.get(f'hint_id_{idx}')
                    h_title = request.POST.get(f'hint_title_{idx}', '').strip()
                    h_text = request.POST.get(f'hint_text_{idx}', '').strip()
                    h_value = request.POST.get(f'hint_value_{idx}', '10').strip()
                    h_num = request.POST.get(f'hint_number_{idx}', '1').strip()
                    h_image = request.FILES.get(f'hint_image_{idx}')
                    
                    if h_id and h_id.isdigit():
                        hint_pk = int(h_id)
                        if hint_pk in existing_hint_ids:
                            submitted_hint_ids.add(hint_pk)
                            hint_obj = Hint.objects.get(pk=hint_pk)
                            hint_obj.title = h_title or hint_obj.title
                            hint_obj.hint_text = h_text
                            hint_obj.hint_number = int(h_num) if h_num.isdigit() else hint_obj.hint_number
                            hint_obj.value = int(h_value) if h_value.lstrip("-").isdigit() else hint_obj.value
                            if h_image:
                                hint_obj.image = h_image
                            hint_obj.save()
                    else:
                        if h_title or h_text:
                            Hint.objects.create(
                                challenge=challenge,
                                title=h_title or "Hint",
                                hint_text=h_text or "",
                                hint_number=int(h_num) if h_num.isdigit() else 1,
                                value=int(h_value) if h_value.lstrip("-").isdigit() else 10,
                                image=h_image
                            )
                            
                # Delete removed hints
                deleted_hint_ids = existing_hint_ids - submitted_hint_ids
                if deleted_hint_ids:
                    Hint.objects.filter(id__in=deleted_hint_ids, challenge=challenge).delete()
                    
            messages.success(request, f'Clinical case "{challenge.title}" updated successfully!')
            return redirect('core:admin_dashboard')
            
        except Exception as e:
            messages.error(request, f'Error updating clinical case: {str(e)}')
            return redirect('core:edit_challenge', pk=pk)

    # GET request
    phases = Phase.objects.all().order_by('id')
    staff_users = CustomUser.objects.filter(is_staff=True).order_by('username')
    existing_hints = challenge.hint_set.all().order_by('hint_number', 'id')
    
    specialties = [
        'Neurologie', 'Cardiologie', 'Pneumologie', 'Gastrologie', 'Pédiatrie',
        'Rhumatologie', 'Hématologie', 'ORL', 'Endocrinologie', 'Infectiologie',
        'Médecine interne', 'UMC / Réanimation', 'Néphrologie', 'Dermatologie', 'Psychiatrie'
    ]
    difficulties = ['Easy', 'Medium -', 'Medium', 'Medium +', 'Hard']
    
    context = {
        'challenge': challenge,
        'existing_hints': existing_hints,
        'phases': phases,
        'staff_users': staff_users,
        'specialties': specialties,
        'difficulties': difficulties,
        'is_supreme_admin': is_supreme_admin,
        'is_editing': True,
        'active_page': 'manage_cases'
    }
    
    return render(request, 'core/add_challenge.html', context)


@user_passes_test(is_admin)
def manage_challenges(request):
    """
    Management directory of all clinical cases for editing, viewing, and organizing.
    Shows cases authored by current user and other doctors, with 1-click edit buttons.
    """
    user = request.user
    is_supreme_admin = (user.username == "admin")
    
    all_challenges = Challenge.objects.all().select_related('author', 'phase').annotate(
        hints_count=Count('hint', distinct=True),
        submissions_count=Count('submission', distinct=True),
        solved_count=Count('submission', filter=Q(submission__is_correct=True), distinct=True)
    ).order_by('-id')
    
    cases_list = []
    my_cases = []
    other_cases = []
    
    for ch in all_challenges:
        author_name = ch.author.username if ch.author else "Unassigned"
        is_my_case = (ch.author == user)
        can_edit = is_supreme_admin or is_my_case
        
        item = {
            'id': ch.id,
            'title': ch.title,
            'description': ch.description,
            'type': ch.type,
            'difficulty': ch.difficulty,
            'points': ch.points,
            'phase_name': ch.phase.title if ch.phase else "Main",
            'is_visible': ch.is_visible,
            'author_name': author_name,
            'is_my_case': is_my_case,
            'can_edit': can_edit,
            'hints_count': ch.hints_count,
            'submissions_count': ch.submissions_count,
            'solved_count': ch.solved_count,
        }
        cases_list.append(item)
        if is_my_case:
            my_cases.append(item)
        else:
            other_cases.append(item)
            
    phases = Phase.objects.all().order_by('id')
    specialties = sorted(list(set(c['type'] for c in cases_list if c['type'])))
    
    context = {
        'all_cases': cases_list,
        'my_cases': my_cases,
        'other_cases': other_cases,
        'phases': phases,
        'specialties': specialties,
        'is_supreme_admin': is_supreme_admin,
        'active_page': 'manage_cases'
    }
    return render(request, 'core/manage_challenges.html', context)


@user_passes_test(is_admin)
def delete_challenge(request, pk):
    """
    Safely delete a clinical case and its attached hints/submissions.
    """
    if request.method != 'POST':
        return redirect('core:manage_challenges')
        
    challenge = get_object_or_404(Challenge, pk=pk)
    user = request.user
    is_supreme_admin = (user.username == "admin")
    
    if not is_supreme_admin and challenge.author != user:
        messages.error(request, 'Permission denied: You can only delete clinical cases you authored.')
        return redirect('core:manage_challenges')
        
    title = challenge.title
    challenge.delete()
    messages.success(request, f'Clinical case "#{pk} - {title}" has been deleted successfully.')
    return redirect('core:manage_challenges')
