from django.http import JsonResponse, HttpResponseRedirect


class RequireLogin:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        browser = 'text/html' in request.headers.get('Accept', '')
        if (request.path_info in ('/healthz', '/readyz') or request.path_info.startswith('/auth/')
                or request.session.get('factory_identity')):
            response = self.get_response(request)
            if browser and request.path_info == '/auth/callback' and response.get('Location') == '/auth/me':
                response['Location'] = '/'
            elif browser and request.path_info == '/auth/logout' and response.status_code == 200:
                response.status_code = 303
                response['Location'] = '/auth/welcome'
            return response
        if request.method == 'GET' and browser:
            return HttpResponseRedirect('/auth/welcome')
        return JsonResponse({'error': 'Sign in to continue.'}, status=401)
