# The plugins are pinned: two machines generate the same code.
PROTOC_GEN_GO := v1.36.11
PROTOC_GEN_GO_GRPC := v1.5.1
BIN := $(CURDIR)/.bin
PROTOS := $(shell find proto -name '*.proto')
# Each proto's Go package follows its path: proto/notes/v1/notes.proto is $(MODULE)/gen/notes/v1, package notesv1. The
# plugins get it as M options, not as a go_package option in the .proto, so the module path is written once (go.mod)
# and the generated descriptors hold no Go import path that a rename of the module would have to rewrite.
MODULE := $(shell go list -m)
SPACE := $(subst ,, )
GO_PACKAGES = $(subst $(SPACE),,$(foreach f,$(PROTOS:proto/%=%),,M$(f)=$(MODULE)/gen/$(patsubst %/,%,$(dir $(f)));$(subst /,,$(patsubst %/,%,$(dir $(f))))))

.PHONY: tools proto check check-code run

tools:
	@mkdir -p $(BIN)
	@test -x $(BIN)/protoc-gen-go || GOBIN=$(BIN) go install google.golang.org/protobuf/cmd/protoc-gen-go@$(PROTOC_GEN_GO)
	@test -x $(BIN)/protoc-gen-go-grpc || GOBIN=$(BIN) go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@$(PROTOC_GEN_GO_GRPC)

proto: tools
	@mkdir -p gen
	protoc -I proto \
		--plugin=protoc-gen-go=$(BIN)/protoc-gen-go --go_out=gen '--go_opt=paths=source_relative$(GO_PACKAGES)' \
		--plugin=protoc-gen-go-grpc=$(BIN)/protoc-gen-go-grpc --go-grpc_out=gen '--go-grpc_opt=paths=source_relative$(GO_PACKAGES)' \
		$(PROTOS)

# check regenerates gen/ from proto/, then vets and tests. check-code does the same on gen/ as committed (scripts/check.sh
# uses it where protoc is not installed).
check: proto check-code

check-code:
	@test -z "$$(gofmt -l .)" || { echo "not gofmt-formatted:"; gofmt -l .; exit 1; }
	go vet ./...
	go test -race -count=1 ./...

run:
	go run ./cmd/server
