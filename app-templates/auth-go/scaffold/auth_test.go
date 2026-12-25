package factoryauth

import (
	"path/filepath"
	"testing"
	"time"
)

func TestKeySurvivesReopenButNotOwnerRevocation(t *testing.T) {
	filename := filepath.Join(t.TempDir(), "auth.db")
	store, err := Open(filename)
	if err != nil {
		t.Fatal(err)
	}
	key, err := store.Issue("inventory", "notes:read", time.Now().Add(time.Hour).Unix())
	if err != nil {
		t.Fatal(err)
	}
	store.Close()
	store, err = Open(filename)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	keys, err := store.Keys("inventory")
	if err != nil || len(keys) != 1 {
		t.Fatal("missing key metadata")
	}
	if ok, err := store.Revoke("other", keys[0].ID); err != nil || ok {
		t.Fatal("wrong owner revoked key")
	}
	if owner, err := store.Authenticate(key, "notes:read"); err != nil || owner != "inventory" {
		t.Fatal("valid key rejected")
	}
	if _, err := store.Authenticate(key, "notes:write"); err == nil {
		t.Fatal("wrong scope accepted")
	}
	if ok, err := store.Revoke("inventory", keys[0].ID); err != nil || !ok {
		t.Fatal("revocation failed")
	}
	if _, err := store.Authenticate(key, "notes:read"); err == nil {
		t.Fatal("revoked key accepted")
	}
}
