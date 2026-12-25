package storage

import (
	"errors"
	"fmt"
	"sync"
	"testing"
)

func TestAPutValueIsReadBack(t *testing.T) {
	e := NewMemory()
	if err := e.Put("k", []byte("v")); err != nil {
		t.Fatal(err)
	}
	got, err := e.Get("k")
	if err != nil || string(got) != "v" {
		t.Fatalf("got %q, %v", got, err)
	}
}

func TestADeletedKeyIsNotFound(t *testing.T) {
	e := NewMemory()
	_ = e.Put("k", []byte("v"))
	_ = e.Delete("k")
	if _, err := e.Get("k"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("got %v", err)
	}
}

func TestConcurrentWritersNeverRace(t *testing.T) {
	e := NewMemory()
	var wg sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			_ = e.Put(fmt.Sprint(i%4), []byte{byte(i)})
			_, _ = e.Get(fmt.Sprint(i % 4))
		}(i)
	}
	wg.Wait()
}
