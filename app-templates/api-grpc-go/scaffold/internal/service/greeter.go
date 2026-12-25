package service

import (
	"context"

	greeterv1 "example.com/app/gen/greeter/v1"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// Greeter implements greeter.v1.GreeterService.
type Greeter struct {
	greeterv1.UnimplementedGreeterServiceServer
}

func (Greeter) SayHello(ctx context.Context, req *greeterv1.SayHelloRequest) (*greeterv1.SayHelloResponse, error) {
	if err := ctx.Err(); err != nil {
		return nil, status.FromContextError(err).Err()
	}
	if req.GetName() == "" {
		return nil, status.Error(codes.InvalidArgument, "name is required")
	}
	return &greeterv1.SayHelloResponse{Message: "Hello, " + req.GetName()}, nil
}
