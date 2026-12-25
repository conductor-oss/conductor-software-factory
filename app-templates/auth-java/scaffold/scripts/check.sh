#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mvn -q package
mvn -q dependency:build-classpath -Dmdep.outputFile=target/test-classpath
java -cp "target/classes:$(cat target/test-classpath)" --source 21 examples/KeyCheck.java
