from backend.config.http import endpoint, identifier, payload, string
from backend.providers import services


def fields(data):
    return dict(base_url=string(data, "base_url", 500) if "base_url" in data else None,
                model=string(data, "model") if "model" in data else None,
                api_key=string(data, "api_key", 2000) if "api_key" in data else None)


@endpoint("GET")
def catalog(request):
    return services.catalog()


@endpoint("GET", "POST")
def profiles(request):
    if request.method == "GET":
        return services.profiles(request.user)
    data = payload(request, "base_url", "model", "api_key")
    return services.update_profile(request.user, None, None, fields(data))


@endpoint("PUT", "DELETE")
def personal(request, pk):
    delete = request.method == "DELETE"
    data = payload(request, "version") if delete else payload(request, "version", "base_url", "model", "api_key")
    return services.update_profile(request.user, pk, identifier(data, "version"), None if delete else fields(data))


@endpoint("POST")
def test_key(request, pk):
    return services.test_key(request.user, pk, identifier(payload(request, "version"), "version"))
