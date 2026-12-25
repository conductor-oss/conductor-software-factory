package main

import (
	"context"
	"net/http"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

func authorizeRPC(ctx context.Context) error {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://login:4180/auth/auth", nil)
	if err != nil {
		return status.Error(codes.Internal, "could not check session")
	}
	for _, cookie := range metadata.ValueFromIncomingContext(ctx, "cookie") {
		request.Header.Add("Cookie", cookie)
	}
	if request.Header.Get("Cookie") == "" {
		return status.Error(codes.Unauthenticated, "sign in to the application first")
	}
	response, err := http.DefaultTransport.RoundTrip(request)
	if err != nil {
		return status.Error(codes.Unavailable, "session verification unavailable")
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusAccepted {
		return status.Error(codes.Unauthenticated, "invalid session")
	}
	return nil
}

func authorizeUnary(ctx context.Context, req any, _ *grpc.UnaryServerInfo, next grpc.UnaryHandler) (any, error) {
	if err := authorizeRPC(ctx); err != nil {
		return nil, err
	}
	return next(ctx, req)
}

func authorizeStream(srv any, stream grpc.ServerStream, _ *grpc.StreamServerInfo, next grpc.StreamHandler) error {
	if err := authorizeRPC(stream.Context()); err != nil {
		return err
	}
	return next(srv, stream)
}
