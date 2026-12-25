package main

import (
	"bufio"
	"context"
	"crypto/tls"
	"crypto/x509"
	auth "example.com/factoryauth"
	"fmt"
	"github.com/coreos/go-oidc/v3/oidc"
	"net/http"
	"os"
)

func main() {
	env := os.Getenv
	ca, err := os.ReadFile(env("SSL_CERT_FILE"))
	pool := x509.NewCertPool()
	if err != nil || !pool.AppendCertsFromPEM(ca) {
		panic("missing proof CA")
	}
	ctx := oidc.ClientContext(context.Background(), &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool}}})
	store, err := auth.Open(env("AUTH_DB"))
	if err != nil {
		panic(err)
	}
	defer store.Close()
	login, err := auth.Discover(ctx, store, env("OIDC_ISSUER"), env("OIDC_CLIENT_ID"), env("OIDC_CLIENT_SECRET"), env("OIDC_REDIRECT_URI"))
	if err != nil {
		panic(err)
	}
	if os.Args[1] == "begin" {
		start, err := login.Begin()
		if err != nil {
			panic(err)
		}
		fmt.Println(start.URL)
		fmt.Println(start.Binding)
		return
	}
	scanner := bufio.NewScanner(os.Stdin)
	fields := make([]string, 3)
	for index := range fields {
		if !scanner.Scan() {
			panic("missing input")
		}
		fields[index] = scanner.Text()
	}
	identity, err := login.Finish(ctx, fields[0], fields[1], fields[2])
	if err != nil {
		panic(err)
	}
	fmt.Println(identity.Issuer)
	fmt.Println(identity.Subject)
}
