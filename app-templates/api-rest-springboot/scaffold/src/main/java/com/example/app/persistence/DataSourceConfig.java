package com.example.app.persistence;

import com.zaxxer.hikari.HikariDataSource;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/**
 * The connection pool, over the database {@link Database#resolve} picks: SQLite by default, PostgreSQL when
 * DATABASE_URL (or SPRING_DATASOURCE_URL) is set. Flyway applies db/migration/{vendor} to it at start, and the
 * readiness probe checks it. The pool's own settings bind from spring.datasource.hikari (application.yml).
 */
@Configuration(proxyBeanMethods = false)
public class DataSourceConfig {
  @Bean
  @ConfigurationProperties("spring.datasource.hikari")
  public HikariDataSource dataSource(Environment env) {
    Database db = Database.resolve(env::getProperty);
    HikariDataSource ds = new HikariDataSource();
    ds.setJdbcUrl(db.url());
    ds.setUsername(db.username());
    ds.setPassword(db.password());
    return ds;
  }
}
