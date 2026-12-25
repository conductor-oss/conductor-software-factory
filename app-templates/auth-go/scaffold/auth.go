package factoryauth

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	_ "embed"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/coreos/go-oidc/v3/oidc"
	"golang.org/x/oauth2"
	_ "modernc.org/sqlite"
)

//go:embed schema.sql
var schema string

type Store struct{ db *sql.DB }
type KeyInfo struct {
	ID, Scope string
	Expires   int64
}
type Identity struct {
	Issuer  string `json:"issuer"`
	Subject string `json:"subject"`
}
type Start struct{ URL, Binding string }

func Open(filename string) (*Store, error) {
	absolute, err := filepath.Abs(filename)
	if err != nil {
		return nil, err
	}
	file, err := os.OpenFile(absolute, os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	if err = file.Close(); err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlite", (&url.URL{Scheme: "file", Path: absolute}).String())
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	if _, err = db.Exec(schema); err != nil {
		db.Close()
		return nil, err
	}
	return &Store{db}, nil
}
func (store *Store) Close() error { return store.db.Close() }
func random() string {
	var data [32]byte
	rand.Read(data[:])
	return base64.RawURLEncoding.EncodeToString(data[:])
}
func digest(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}
func (store *Store) Issue(owner, scope string, expires int64) (string, error) {
	if owner == "" || scope == "" || expires <= time.Now().Unix() {
		return "", errors.New("owner, scope and future expiry required")
	}
	key := "ak_" + random()
	_, err := store.db.Exec("INSERT INTO auth_keys VALUES (?,?,?,?)", digest(key), owner, scope, expires)
	if err != nil {
		return "", err
	}
	return key, nil
}
func (store *Store) Keys(owner string) ([]KeyInfo, error) {
	rows, err := store.db.Query("SELECT id,scope,expires FROM auth_keys WHERE owner=? ORDER BY id", owner)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	keys := []KeyInfo{}
	for rows.Next() {
		var key KeyInfo
		if err := rows.Scan(&key.ID, &key.Scope, &key.Expires); err != nil {
			return nil, err
		}
		keys = append(keys, key)
	}
	return keys, rows.Err()
}
func (store *Store) Revoke(owner, id string) (bool, error) {
	result, err := store.db.Exec("DELETE FROM auth_keys WHERE owner=? AND id=?", owner, id)
	if err != nil {
		return false, err
	}
	count, err := result.RowsAffected()
	return count == 1, err
}
func (store *Store) Authenticate(key, scope string) (string, error) {
	if len(key) != 46 || !strings.HasPrefix(key, "ak_") {
		return "", sql.ErrNoRows
	}
	var owner string
	err := store.db.QueryRow("SELECT owner FROM auth_keys WHERE id=? AND scope=? AND expires>unixepoch()", digest(key), scope).Scan(&owner)
	return owner, err
}

type Login struct {
	store    *Store
	issuer   string
	provider *oidc.IDTokenVerifier
	client   oauth2.Config
}

func https(raw string) bool {
	parsed, err := url.Parse(raw)
	return err == nil && parsed.Scheme == "https" && parsed.Hostname() != "" && parsed.User == nil && parsed.Fragment == ""
}
func Discover(ctx context.Context, store *Store, issuer, clientID, secret, redirect string) (*Login, error) {
	if !https(issuer) || strings.Contains(issuer, "?") || !https(redirect) || strings.Contains(redirect, "?") || clientID == "" || secret == "" {
		return nil, errors.New("invalid relying party configuration")
	}
	provider, err := oidc.NewProvider(ctx, issuer)
	if err != nil {
		return nil, err
	}
	endpoint := provider.Endpoint()
	var metadata struct {
		JWKS string `json:"jwks_uri"`
	}
	if err := provider.Claims(&metadata); err != nil {
		return nil, err
	}
	if !https(endpoint.AuthURL) || !https(endpoint.TokenURL) || !https(metadata.JWKS) {
		return nil, errors.New("insecure discovery endpoint")
	}
	endpoint.AuthStyle = oauth2.AuthStyleInHeader
	return &Login{store, issuer, provider.Verifier(&oidc.Config{ClientID: clientID, SupportedSigningAlgs: []string{oidc.RS256}}), oauth2.Config{ClientID: clientID, ClientSecret: secret, RedirectURL: redirect, Scopes: []string{oidc.ScopeOpenID}, Endpoint: endpoint}}, nil
}
func (login *Login) Begin() (Start, error) {
	binding, state, nonce, verifier := random(), random(), random(), oauth2.GenerateVerifier()
	if _, err := login.store.db.Exec("DELETE FROM auth_attempts WHERE expires<=unixepoch()"); err != nil {
		return Start{}, err
	}
	if _, err := login.store.db.Exec("INSERT INTO auth_attempts VALUES (?,?,?,?,unixepoch()+600)", digest(binding), state, nonce, verifier); err != nil {
		return Start{}, err
	}
	return Start{login.client.AuthCodeURL(state, oidc.Nonce(nonce), oauth2.S256ChallengeOption(verifier)), binding}, nil
}
func (login *Login) Finish(ctx context.Context, binding, state, code string) (Identity, error) {
	var nonce, verifier string
	err := login.store.db.QueryRow("DELETE FROM auth_attempts WHERE binding=? AND state=? AND expires>unixepoch() RETURNING nonce,verifier", digest(binding), state).Scan(&nonce, &verifier)
	if err != nil || code == "" {
		return Identity{}, errors.New("invalid login attempt")
	}
	token, err := login.client.Exchange(ctx, code, oauth2.VerifierOption(verifier))
	if err != nil {
		return Identity{}, errors.New("authorization code exchange failed")
	}
	raw, _ := token.Extra("id_token").(string)
	identity, err := login.provider.Verify(ctx, raw)
	if err != nil {
		return Identity{}, errors.New("invalid ID token")
	}
	var claims struct {
		AZP string `json:"azp"`
	}
	err = identity.Claims(&claims)
	if err != nil || identity.Issuer != login.issuer || identity.Subject == "" || identity.Nonce != nonce || identity.IssuedAt.IsZero() || identity.IssuedAt.After(time.Now().Add(time.Minute)) || ((len(identity.Audience) > 1 || claims.AZP != "") && claims.AZP != login.client.ClientID) {
		return Identity{}, errors.New("invalid identity")
	}
	return Identity{identity.Issuer, identity.Subject}, nil
}
