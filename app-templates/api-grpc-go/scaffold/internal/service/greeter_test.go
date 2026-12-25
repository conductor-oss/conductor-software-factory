package service

import (
	"context"
	"net"
	"testing"

	greeterv1 "example.com/app/gen/greeter/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
)

func client(t *testing.T) greeterv1.GreeterServiceClient {
	t.Helper()
	lis := bufconn.Listen(1 << 20)
	srv := grpc.NewServer()
	greeterv1.RegisterGreeterServiceServer(srv, Greeter{})
	go func() { _ = srv.Serve(lis) }()
	t.Cleanup(srv.Stop)
	conn, err := grpc.NewClient("passthrough:///bufnet",
		grpc.WithContextDialer(func(context.Context, string) (net.Conn, error) { return lis.Dial() }),
		grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	return greeterv1.NewGreeterServiceClient(conn)
}

func TestSayHelloGreetsByName(t *testing.T) {
	res, err := client(t).SayHello(context.Background(), &greeterv1.SayHelloRequest{Name: "Ada"})
	if err != nil {
		t.Fatal(err)
	}
	if res.GetMessage() != "Hello, Ada" {
		t.Fatalf("got %q", res.GetMessage())
	}
}

func TestSayHelloWithoutANameIsInvalid(t *testing.T) {
	_, err := client(t).SayHello(context.Background(), &greeterv1.SayHelloRequest{})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("got %v", err)
	}
}
